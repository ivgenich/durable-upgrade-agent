"""Which install a tree gets, and that yarn v1 gets npm's isolation: no repo config, no scripts, the proxy, the
hardened container. No Docker: the argv is checked."""

import io
import itertools
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from ddra.sandbox import checks, egress_proxy, install_record, installers, volumes, yarn_cache
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.docker_runner import Completed, RunSpec, run_argv
from ddra.sandbox.egress_proxy import Egress, EgressNames
from ddra.sandbox.installers import UnsupportedLockfileError

V1 = b'# yarn lockfile v1\n\n\nis-number@7.0.0:\n  version "7.0.0"\n'


def tree(files: dict[str, bytes], links: dict[str, str] | None = None) -> CanonicalTree:
    return CanonicalTree({p: BaseFile(c, sha256(c), False) for p, c in files.items()}, links or {})


def test_the_lockfile_picks_the_installer() -> None:
    assert installers.for_tree(tree({"package.json": b"{}", "yarn.lock": V1})) is installers.YARN
    assert installers.for_tree(tree({"package.json": b"{}", "package-lock.json": b"{}"})) is installers.NPM
    assert installers.for_tree(tree({"package.json": b"{}"})) is installers.NPM  # no lockfile: npm ci fails itself
    assert installers.for_tree(tree({"sub/yarn.lock": V1, "package-lock.json": b"{}"})) is installers.NPM


@pytest.mark.parametrize(
    "files",
    [
        {"yarn.lock": V1, "package-lock.json": b"{}"},
        {"yarn.lock": b"__metadata:\n  version: 6\n"},
        {"pnpm-lock.yaml": b"lockfileVersion: 9\n"},
    ],
)
def test_layouts_no_installer_reads_are_refused(files: dict[str, bytes]) -> None:
    with pytest.raises(UnsupportedLockfileError):
        installers.for_tree(tree(files))


def test_a_symlinked_lockfile_is_refused() -> None:
    with pytest.raises(UnsupportedLockfileError):
        installers.for_tree(tree({"real.lock": V1}, {"yarn.lock": "real.lock"}))


def test_yarn_command_is_frozen_scriptless_and_reads_no_rc_file() -> None:
    cmd = installers.YARN_INSTALL  # the install itself (the version probe also reads no rc file)
    assert cmd in installers.YARN.command
    assert installers.YARN.command.count("--no-default-rc") == 2
    flags = ("--frozen-lockfile", "--ignore-scripts", "--non-interactive", "--no-progress", "--no-default-rc")
    for flag in (*flags, "--ignore-engines"):  # engines: npm ci only warns, yarn v1 would stop
        assert f"{flag} " in cmd + " "
    assert f"--cache-folder {installers.YARN_CACHE}" in cmd
    assert installers.YARN_CACHE.startswith("/sandbox/")  # the run's deps volume, removed with it
    assert 'case "$v" in 1.*)' in installers.YARN.command  # yarn 1 from the image, or nothing
    assert "corepack" not in installers.YARN.command
    env = dict(installers.YARN.env)
    assert env["COREPACK_ENABLE_NETWORK"] == "0"
    assert env["npm_config_userconfig"] == "/ddra-none/user-npmrc"


def test_repo_registry_config_never_reaches_the_install_volume() -> None:
    files = {".npmrc": b"x", ".yarnrc": b'yarn-path "./e.js"', ".yarnrc.yml": b"y", "pkg/.YARNRC": b"z", "a.js": b"1",
             "pkg/.yarnclean": b"index.js"}  # fmt: skip
    data = volumes.tree_tar(tree(files), skip_names=checks.INSTALL_SKIP)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        names = tar.getnames()
    assert names == ["repo/a.js"]


def _pairs(argv: list[str]) -> list[tuple[str, str]]:
    return list(itertools.pairwise(argv))


def test_a_yarn_install_runs_hardened_through_the_proxy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    @contextmanager
    def fake_session(run_id: str, *, lifetime_s: int, attached: tuple[str, ...] = ()) -> Iterator[Egress]:
        yield Egress(EgressNames.for_run(run_id), "http://172.30.0.2:3128")

    def fake_run(spec: RunSpec) -> Completed:
        seen["argv"] = run_argv(spec)
        return Completed(1, "fail", 0.1, False)

    monkeypatch.setattr(volumes, "fill", lambda *a, **k: seen.setdefault("skip", k["skip_names"]))
    monkeypatch.setattr(checks, "run", fake_run)
    monkeypatch.setattr(egress_proxy, "session", fake_session)
    monkeypatch.setattr(Egress, "records", lambda self: ())
    checks.install(tree({"package.json": b"{}", "yarn.lock": V1}), run_id="r1", image="node:24", snapshot_dir=tmp_path)
    argv: list[str] = seen["argv"]
    pairs = _pairs(argv)
    assert ("--network", EgressNames.for_run("r1").network) in pairs
    assert ("-e", "npm_config_https_proxy=http://172.30.0.2:3128") in pairs  # yarn v1 reads npm_config_* too
    assert ("-e", "COREPACK_ENABLE_NETWORK=0") in pairs
    for pair in [("--user", "10001:10001"), ("--cap-drop", "ALL"), ("--security-opt", "no-new-privileges")]:
        assert pair in pairs
    assert "--read-only" in argv
    assert installers.YARN_INSTALL in argv[-1]
    assert "npm ci" not in argv[-1]
    assert {".npmrc", ".yarnrc", ".yarnrc.yml", ".yarnclean"} <= set(seen["skip"])


def _fake_install(
    monkeypatch: pytest.MonkeyPatch,
    seen: dict[str, Any],
    record: bytes | None,
    installed: dict[str, bytes] | None = None,
) -> None:
    @contextmanager
    def fake_session(run_id: str, *, lifetime_s: int, attached: tuple[str, ...] = ()) -> Iterator[Egress]:
        yield Egress(EgressNames.for_run(run_id), "http://172.30.0.2:3128")

    def fake_run(spec: RunSpec) -> Completed:
        seen["argv"] = run_argv(spec)
        return Completed(0, "ok", 0.1, False)

    monkeypatch.setattr(volumes, "fill", lambda *a, **k: None)
    monkeypatch.setattr(volumes, "export_node_modules", lambda *a, **k: seen.setdefault("exported", True))
    monkeypatch.setattr(checks, "run", fake_run)
    monkeypatch.setattr(egress_proxy, "session", fake_session)
    monkeypatch.setattr(Egress, "records", lambda self: ())
    monkeypatch.setattr(install_record, "read_record", lambda volume, path, run_id=None: record)
    monkeypatch.setattr(install_record, "read_installed", lambda volume, run_id=None: installed or {})
    monkeypatch.setattr(yarn_cache.CacheReader, "metadata", lambda self: [])  # an empty yarn cache


def test_every_install_ends_with_the_link_check(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = {}
    _fake_install(monkeypatch, seen, b'{"lockfileEntries": {"is-number@7.0.0": null}}')
    result = checks.install(
        tree({"package.json": b"{}", "yarn.lock": V1}), run_id="r1", image="n", snapshot_dir=tmp_path
    )
    assert result.passed
    assert install_record.LINK_CHECK in seen["argv"][-1]
    custom = checks.install(
        tree({"package.json": b"{}", "yarn.lock": V1}), run_id="r1", image="n", snapshot_dir=tmp_path, command="true"
    )
    assert custom.passed
    assert install_record.LINK_CHECK in seen["argv"][-1]  # a caller's own command gets it too


def test_an_install_the_lockfile_does_not_match_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = {}
    _fake_install(monkeypatch, seen, b'{"lockfileEntries": {"bar@^1.0.0": "https://registry.yarnpkg.com/b.tgz"}}')
    result = checks.install(
        tree({"package.json": b"{}", "yarn.lock": V1}), run_id="r1", image="n", snapshot_dir=tmp_path
    )
    assert result.exit_code == install_record.EXIT_RECORD
    assert "bar@^1.0.0" in result.output_tail
    assert "exported" not in seen  # no snapshot for an install we refuse


def test_an_install_whose_packages_the_lockfile_does_not_pin_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """P2: the record matches the lock, but node_modules holds bar 1.0.0, which the lock does not pin."""
    seen: dict[str, Any] = {}
    on_disk = {"node_modules/bar/package.json": b'{"name": "bar", "version": "1.0.0"}'}
    _fake_install(monkeypatch, seen, b'{"lockfileEntries": {"is-number@7.0.0": null}}', on_disk)
    result = checks.install(
        tree({"package.json": b"{}", "yarn.lock": V1}), run_id="r1", image="n", snapshot_dir=tmp_path
    )
    assert result.exit_code == install_record.EXIT_RECORD
    assert "bar@1.0.0" in result.output_tail
    assert "exported" not in seen
