"""A check gets every node_modules folder the install made, not only the root one: a workspace install keeps a
second version of a package in the workspace's own node_modules. Needs Docker; no network."""

import uuid
from pathlib import Path

import pytest

from ddra.sandbox import checks, volumes
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256

pytestmark = pytest.mark.docker


def _file(data: bytes) -> BaseFile:
    return BaseFile(data, sha256(data), False)


def test_nested_node_modules_reach_the_check(tmp_path: Path, node_image: str) -> None:
    installed = {  # what an install left in the deps volume
        "package.json": b"{}",
        "node_modules/dep/index.js": b"module.exports = 'root';\n",
        "packages/a/package.json": b"{}",
        "packages/a/node_modules/dep/index.js": b"module.exports = 'nested';\n",
    }
    run_id = f"test-ws-{uuid.uuid4().hex[:8]}"
    try:
        volumes.fill(checks.deps_volume(run_id), CanonicalTree({p: _file(c) for p, c in installed.items()}, {}),
                     run_id=run_id)  # fmt: skip
        tree = CanonicalTree({"package.json": _file(b"{}"), "packages/a/package.json": _file(b"{}")}, {})
        tree.deps_snapshot = tmp_path
        script = "cd packages/a && node -e \"process.stdout.write(require('dep'))\""
        result = checks.run_check(tree, run_id=run_id, check_no=1, image=node_image, command=script, timeout_s=60)
        assert result.passed, result.output_tail
        assert result.output_tail.endswith("nested")
    finally:
        checks.cleanup(run_id)
