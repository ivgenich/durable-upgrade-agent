"""A path the model got wrong is a tool error it can correct, named as the model gave it; a fault of the host is not."""

import errno
from pathlib import Path
from typing import Any

import pytest

from ddra.agent.tool_executor import ToolResult, execute
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.checks import CheckResult

PKG = "node_modules/dep/index.js"


@pytest.fixture
def tree(tmp_path: Path) -> CanonicalTree:
    files = {"package.json": b"{}", "src/a.js": b"1\n"}
    tree = CanonicalTree({p: BaseFile(c, sha256(c), False) for p, c in files.items()}, {}, tmp_path / "snap")
    installed = tmp_path / "snap" / PKG
    installed.parent.mkdir(parents=True)
    installed.write_text("module.exports = 1\n")
    return tree


def _run(tree: CanonicalTree, name: str, **args: Any) -> ToolResult:
    return execute(name, args, tree, lambda: CheckResult(0, "", 0, False))


@pytest.mark.parametrize("tool", ["read_file", "edit_file"])
@pytest.mark.parametrize(
    ("path", "says"),
    [
        (f"{PKG}/inner.js", "NotADirectoryError"),  # a file used as a folder
        (f"node_modules/{'a' * 300}.js", "File name too long"),
        ("node_modules/dep/missing.js", "FileNotFoundError"),
        ("node_modules/dep", "IsADirectoryError"),
        ("src/missing.js", "FileNotFoundError"),
        ("src/a.js/inner.js", "FileNotFoundError"),
    ],
)
def test_a_wrong_path_is_a_tool_error_without_the_hosts_path(
    tree: CanonicalTree, tmp_path: Path, tool: str, path: str, says: str
) -> None:
    result = _run(tree, tool, path=path, old_string="a", new_string="b")
    assert result.is_error
    assert says in result.content
    assert result.content.endswith(f": {path}")
    assert str(tmp_path) not in result.content
    assert "snap" not in result.content


@pytest.mark.parametrize("code", [errno.EIO, errno.ENOSPC, errno.EACCES, errno.EMFILE])
def test_a_host_fault_is_not_shown_to_the_model(
    tree: CanonicalTree, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    def broken(_self: Path) -> bytes:
        raise OSError(code, "host trouble")

    monkeypatch.setattr(Path, "read_bytes", broken)
    with pytest.raises(OSError, match="host trouble"):
        _run(tree, "read_file", path=PKG)


def test_a_test_run_that_breaks_on_the_host_is_not_the_models_path(tree: CanonicalTree) -> None:
    """run_tests opens no path of the model's, even when the call carries one."""

    def broken() -> CheckResult:
        raise NotADirectoryError(errno.ENOTDIR, "Not a directory", "/host/work")

    with pytest.raises(NotADirectoryError):
        execute("run_tests", {"path": "src/a.js"}, tree, broken)
