"""read_installed reads every regular package.json under a node_modules folder of the deps volume, and nothing
through a symlink (a yarn workspace link). Needs Docker; no network."""

import json
import subprocess
import uuid

import pytest

from ddra.sandbox import checks, install_record, volumes
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.docker_runner import HELPER_IMAGE, SANDBOX_USER, labels

pytestmark = pytest.mark.docker


def _file(data: bytes) -> BaseFile:
    return BaseFile(data, sha256(data), False)


def test_read_installed_walks_the_install_tree_without_following_links() -> None:
    pkg = json.dumps({"name": "dep", "version": "1.0.0"}).encode()
    files = {
        "package.json": b"{}",
        "packages/a/package.json": b"{}",
        "node_modules/dep/package.json": pkg,
        "node_modules/@s/x/node_modules/y/package.json": b"odd \xff name",
        "packages/a/node_modules/dep/package.json": pkg,
        "lib/package.json": b"{}",
    }
    run_id = f"test-installed-{uuid.uuid4().hex[:8]}"
    try:
        volume = checks.deps_volume(run_id)
        tree = CanonicalTree({p: _file(c) for p, c in files.items()}, {"node_modules/a": "../packages/a"})
        volumes.fill(volume, tree, run_id=run_id)
        found = install_record.read_installed(volume, run_id=run_id)
    finally:
        checks.cleanup(run_id)
    assert found == {p: c for p, c in files.items() if "node_modules/" in p}


def test_a_package_folder_nobody_can_read_fails_the_read() -> None:
    """P5: install-time code can chmod 000 a package folder; find's error must not be lost in the pipe."""
    ok = json.dumps({"name": "ok", "version": "1.0.0"}).encode()
    files = {"package.json": b"{}", "node_modules/ok/package.json": ok, "node_modules/evil/package.json": ok}
    run_id = f"test-installed-{uuid.uuid4().hex[:8]}"
    try:
        volume = checks.deps_volume(run_id)
        volumes.fill(volume, CanonicalTree({p: _file(c) for p, c in files.items()}, {}), run_id=run_id)
        chmod = ["docker", "run", "--rm", "--network", "none", *labels(run_id), "--cap-drop", "ALL"]
        chmod += ["--user", SANDBOX_USER, "-v", f"{volume}:/deps", HELPER_IMAGE]
        chmod += ["chmod", "000", "/deps/repo/node_modules/evil"]
        subprocess.run(chmod, check=True, capture_output=True)
        with pytest.raises(RuntimeError, match=r"reading the installed package\.json files failed"):
            install_record.read_installed(volume, run_id=run_id)
    finally:
        checks.cleanup(run_id)
