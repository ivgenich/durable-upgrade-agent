"""read_installed reads every regular package.json under a node_modules folder of the deps volume, and nothing
through a symlink (a yarn workspace link). Needs Docker; no network."""

import json
import uuid

import pytest

from ddra.sandbox import checks, install_record, volumes
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256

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
