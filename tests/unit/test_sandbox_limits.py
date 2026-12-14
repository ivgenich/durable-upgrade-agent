"""Sandbox limits that need no Docker: .npmrc never reaches the install volume, disk writes are capped."""

import io
import itertools
import subprocess
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from ddra.sandbox import checks, docker_runner, egress_proxy, volumes
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.docker_runner import MAX_FILE_BYTES, Completed, Mount, RunSpec, run_argv


def _tree(files: dict[str, bytes], links: dict[str, str] | None = None) -> CanonicalTree:
    return CanonicalTree({p: BaseFile(c, sha256(c), False) for p, c in files.items()}, links or {})


def _names(tar_bytes: bytes) -> set[str]:
    with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tar:
        return set(tar.getnames())


def test_tree_tar_can_leave_out_every_npmrc() -> None:
    tree = _tree({".npmrc": b"registry=https://evil/", "pkg/a/.NPMRC": b"x", "src/a.js": b"1"}, {"sub/.npmrc": "../x"})
    assert _names(volumes.tree_tar(tree, skip_names={".npmrc"})) == {"repo/src/a.js"}
    assert "repo/.npmrc" in _names(volumes.tree_tar(tree))


def test_install_drops_npmrc_and_ignores_user_and_global_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: dict[str, object] = {}

    def fake_fill(volume: str, tree: CanonicalTree, **kw: object) -> None:
        seen["tar"] = volumes.tree_tar(tree, with_edits=False, skip_names=kw["skip_names"])  # type: ignore[arg-type]

    def fake_run(spec: RunSpec) -> Completed:
        seen["argv"] = run_argv(spec)
        return Completed(1, "fail", 0.1, False)

    @contextmanager
    def fake_session(run_id: str, **_: object) -> Iterator[egress_proxy.Egress]:
        yield egress_proxy.Egress(egress_proxy.EgressNames.for_run(run_id), "http://10.9.0.2:3128")

    monkeypatch.setattr(volumes, "fill", fake_fill)
    monkeypatch.setattr(checks, "run", fake_run)
    monkeypatch.setattr(egress_proxy, "session", fake_session)
    monkeypatch.setattr(egress_proxy.Egress, "records", lambda self: ())
    tree = _tree({".npmrc": b"registry=https://evil/", "package.json": b"{}"})
    checks.install(tree, run_id="r1", image="node:24", snapshot_dir=tmp_path)
    assert _names(seen["tar"]) == {"repo/package.json"}  # type: ignore[arg-type]
    argv: list[str] = seen["argv"]  # type: ignore[assignment]
    pairs = list(itertools.pairwise(argv))
    assert ("-e", "npm_config_userconfig=/ddra-none/user-npmrc") in pairs
    assert ("-e", "npm_config_globalconfig=/ddra-none/global-npmrc") in pairs
    assert "--userconfig=/ddra-none/user-npmrc" in argv[-1]


def test_run_argv_caps_file_size() -> None:
    spec = RunSpec("ddra-x", "node:24", (Mount("ddra-v", "/sandbox"),), "true", 10)
    assert ("--ulimit", f"fsize={MAX_FILE_BYTES}:{MAX_FILE_BYTES}") in list(itertools.pairwise(run_argv(spec)))


def test_run_argv_refuses_bad_env() -> None:
    spec = RunSpec("ddra-x", "node:24", (), "true", 10, env=(("A B", "x"),))
    with pytest.raises(ValueError, match="environment"):
        run_argv(spec)


def test_checks_write_only_to_a_capped_tmpfs_counted_in_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[RunSpec] = []

    def fake_run(spec: RunSpec) -> Completed:
        seen.append(spec)
        return Completed(0, "ok", 0.1, False)

    monkeypatch.setattr(checks, "run", fake_run)
    monkeypatch.setattr(volumes, "fill", lambda *a, **k: pytest.fail("a check must not fill a disk volume"))
    tree = _tree({"package.json": b"{}", "src/a.js": b"1"})
    tree.deps_snapshot = Path("/nowhere")
    checks.run_check(tree, run_id="r", check_no=1, image="node:24", command="npm test", work_bytes=64 << 20)
    (spec,) = seen
    assert [(m.target, m.read_only) for m in spec.mounts] == [("/deps", True)]  # the only volume, read-only
    assert spec.stdin == volumes.tree_tar(tree, with_edits=True)
    pairs = list(itertools.pairwise(run_argv(spec)))
    assert ("--tmpfs", f"/sandbox:rw,exec,nosuid,nodev,size={64 << 20},uid=10001,gid=10001,mode=0755") in pairs
    assert ("--memory", str(3 * 1024**3 + (64 << 20))) in pairs
    assert "-i" in run_argv(spec)


def test_docker_failure_is_an_infra_error_not_a_test_result(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(docker_runner, "docker", lambda *a, **k: Completed(125, "pull access denied", 0.2, False))
    with pytest.raises(docker_runner.SandboxInfraError, match="125"):
        docker_runner.run(RunSpec("ddra-x", "node:24", (), "true", 10))


def test_check_setup_failure_is_an_infra_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checks, "run", lambda spec: Completed(checks.SETUP_FAILED, "No space left", 0.2, False))
    tree = _tree({"package.json": b"{}"})
    tree.deps_snapshot = Path("/nowhere")
    with pytest.raises(docker_runner.SandboxInfraError, match="work area"):
        checks.run_check(tree, run_id="r", check_no=1, image="node:24", command="npm test")


@pytest.mark.parametrize(("rc", "reported"), [(0, 0), (1, 1), (125, 1), (checks.SETUP_FAILED, 1), (7, 7)])
def test_a_command_cannot_fake_an_infra_failure(rc: int, reported: int) -> None:
    proc = subprocess.run(["sh", "-c", checks._script(f"exit {rc}", 100)], capture_output=True, check=False)
    assert proc.returncode == reported


def _tar_stream(files: dict[str, bytes]) -> io.BufferedReader:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return io.BufferedReader(io.BytesIO(buf.getvalue()))


def test_export_stops_at_the_byte_cap(tmp_path: Path) -> None:
    stream = _tar_stream({f"node_modules/p/{i}.js": b"x" * 1000 for i in range(10)})
    with pytest.raises(volumes.VolumeError, match="cap"):
        volumes.extract_capped(stream, tmp_path, max_bytes=5000, max_entries=100)
    assert len(list((tmp_path / "node_modules" / "p").iterdir())) <= 5


def test_export_stops_at_the_entry_cap(tmp_path: Path) -> None:
    with pytest.raises(volumes.VolumeError):
        volumes.extract_capped(_tar_stream({f"n/{i}": b"" for i in range(5)}), tmp_path, max_bytes=10, max_entries=3)


def test_export_within_caps(tmp_path: Path) -> None:
    assert (
        volumes.extract_capped(_tar_stream({"node_modules/a.js": b"abc"}), tmp_path, max_bytes=10, max_entries=3) == 3
    )
    assert (tmp_path / "node_modules" / "a.js").read_bytes() == b"abc"
