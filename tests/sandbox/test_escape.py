"""The sandbox really contains repository code. Needs Docker; uses node:24-bookworm-slim."""

import json
import resource
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree, sha256
from ddra.sandbox.checks import CheckResult

pytestmark = pytest.mark.docker

LOCK = {"name": "probe", "version": "1.0.0", "lockfileVersion": 3, "requires": True, "packages": {}}
LOCK["packages"] = {"": {"name": "probe", "version": "1.0.0"}}


@pytest.fixture
def sandbox(tmp_path: Path, node_image: str) -> Iterator[tuple[CanonicalTree, str, str]]:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "package.json").write_text(json.dumps({"name": "probe", "version": "1.0.0"}))
    (root / "package-lock.json").write_text(json.dumps(LOCK))
    (root / "index.js").write_text("module.exports = 1;\n")
    (root / "other.js").write_text("base other\n")
    tree = CanonicalTree.from_dir(root)
    run_id = f"test-{uuid.uuid4().hex[:8]}"
    try:
        result = checks.install(tree, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps", timeout_s=120)
        assert result.passed, result.output_tail
        yield tree, run_id, node_image
    finally:
        checks.cleanup(run_id)


def _check(sandbox: tuple[CanonicalTree, str, str], command: str, n: int, timeout_s: int = 60) -> CheckResult:
    tree, run_id, image = sandbox
    return checks.run_check(tree, run_id=run_id, check_no=n, image=image, command=command, timeout_s=timeout_s)


def test_host_env_is_not_visible(sandbox: tuple[CanonicalTree, str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    canary = uuid.uuid4().hex
    monkeypatch.setenv("DDRA_CANARY_SECRET", canary)
    result = _check(sandbox, "env; echo done", 1)
    assert result.passed, result.output_tail
    assert "done" in result.output_tail
    assert canary not in result.output_tail
    assert "DDRA_CANARY_SECRET" not in result.output_tail


def test_network_is_blocked_in_checks(sandbox: tuple[CanonicalTree, str, str]) -> None:
    fetch = (
        "fetch('https://registry.npmjs.org/')"
        ".then(() => process.exit(0), (e) => { console.log(e.cause); process.exit(7) })"
    )
    result = _check(sandbox, f'node -e "{fetch}"', 2)
    assert result.exit_code == 7, result.output_tail


def test_in_container_timeout_kills(sandbox: tuple[CanonicalTree, str, str]) -> None:
    result = _check(sandbox, "sleep 60", 3, timeout_s=2)
    assert result.exit_code in (124, 137), result
    assert result.timed_out
    assert result.duration_s < 30


def test_container_writes_do_not_reach_canonical_tree(sandbox: tuple[CanonicalTree, str, str]) -> None:
    tree = sandbox[0]
    tree.write("index.js", b"module.exports = 2;\n", before_sha256=tree.read("index.js").sha256)
    expected = tree.patch()
    script = "cat index.js; echo hacked > index.js; echo hacked > other.js; echo x > new.js; echo y > ../outside"
    result = _check(sandbox, script, 4)
    assert result.passed, result.output_tail
    assert "module.exports = 2;" in result.output_tail  # the check saw the agent's edit
    assert tree.patch() == expected
    assert tree.patch().files == {"index.js": b"module.exports = 2;\n"}
    assert tree.read("other.js").sha256 == sha256(b"base other\n")
    # the next check starts from a fresh volume: no trace of the previous container's writes
    again = _check(sandbox, "cat other.js; ls; ls ..", 5)
    assert "base other" in again.output_tail
    assert "new.js" not in again.output_tail
    assert "outside" not in again.output_tail


def test_root_fs_read_only_unprivileged_no_caps(sandbox: tuple[CanonicalTree, str, str]) -> None:
    script = (
        "id -u; id -g; grep -E '^(CapEff|CapBnd|NoNewPrivs)' /proc/self/status; "
        "(touch /usr/ddra-probe 2>/dev/null && echo ROOT_WRITABLE) || echo ROOT_READONLY; "
        "touch /tmp/ok && echo TMP_WRITABLE; touch ../ok && echo PARENT_WRITABLE"
    )
    out = _check(sandbox, script, 6).output_tail
    assert out.splitlines()[:2] == ["10001", "10001"]
    assert "CapEff:\t0000000000000000" in out
    assert "NoNewPrivs:\t1" in out
    assert "ROOT_READONLY" in out
    assert "ROOT_WRITABLE" not in out
    assert "TMP_WRITABLE" in out
    assert "PARENT_WRITABLE" in out


def test_total_writes_are_capped_without_touching_the_docker_disk(sandbox: tuple[CanonicalTree, str, str]) -> None:
    tree, run_id, image = sandbox
    cap = 64 * 1024 * 1024
    # Four 32 MiB files: each is far below the per-file fsize limit, together they pass the work-area cap.
    script = "for i in 1 2 3 4; do head -c 33554432 /dev/zero > ../fill$i || exit 9; done; echo WROTE_ALL"
    result = checks.run_check(tree, run_id=run_id, check_no=7, image=image, command=script, work_bytes=cap)
    assert result.exit_code == 9, result.output_tail
    assert "No space left on device" in result.output_tail
    assert "WROTE_ALL" not in result.output_tail
    # Within the cap the same check passes, and it still sees the tree and node_modules setup.
    ok = checks.run_check(tree, run_id=run_id, check_no=8, image=image, command="cat index.js", work_bytes=cap)
    assert ok.passed, ok.output_tail
    assert "module.exports" in ok.output_tail


def _peak_rss_mib() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024  # macOS: bytes, Linux: KiB


def test_output_flood_to_pid1_is_capped_on_the_host(sandbox: tuple[CanonicalTree, str, str]) -> None:
    # R2-01: /proc/1/fd/1 is PID 1's pipe to `docker run`, past the check's own `> /tmp/ddra-out` redirect.
    before = _peak_rss_mib()
    start = time.monotonic()
    result = _check(sandbox, "head -c 268435456 /dev/zero > /proc/1/fd/1; echo FLOOD_DONE", 9)
    took = time.monotonic() - start
    assert not result.passed, result.output_tail
    assert "ddra: the container wrote more than" in result.output_tail
    assert "FLOOD_DONE" not in result.output_tail
    assert not result.timed_out
    assert took < 10
    assert _peak_rss_mib() - before < 64
