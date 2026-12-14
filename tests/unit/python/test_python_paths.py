"""The agent's write allowlist in a Python project, and how the canonical tree and the tools pick it."""

from pathlib import Path

import pytest

from ddra.agent import code_search, tool_executor
from ddra.agent.budget import Budget
from ddra.agent.provider import ToolCall
from ddra.agent.tool_batch import run_tool_batch
from ddra.ecosystems.python.paths import write_refusal
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.sandbox.path_policy import PolicyError

UV = {"pyproject.toml": b'[project]\nname = "app"\n', "uv.lock": b"version = 1\n"}


def tree(tmp_path: Path, files: dict[str, bytes]) -> CanonicalTree:
    for rel, data in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(data)
    return CanonicalTree.from_dir(tmp_path)


@pytest.mark.parametrize("path", ["src/app/client.py", "app.py", "tests/test_client.py", "src/app/types.pyi"])
def test_python_source_and_tests_are_writable(path: str) -> None:
    assert write_refusal(path) is None


@pytest.mark.parametrize(
    "path",
    [
        "conftest.py",
        "tests/conftest.py",
        "pytest.ini",
        "pyproject.toml",
        "setup.cfg",
        "setup.py",
        "tox.ini",
        "noxfile.py",
        "uv.lock",
        "requirements.txt",
        "requirements-dev.txt",
        ".python-version",
        "pip.conf",
        "uv.toml",
        "sitecustomize.py",
        "src/usercustomize.py",
        "src/app/evil.pth",
        "site-packages/httpx/__init__.py",
        ".venv/lib/x.py",
        ".github/workflows/ci.py",
        "docs/conf.py",
        "scripts/release.py",
        "src/app/client.js",
        "package.json",
    ],
)
def test_config_harness_and_non_python_files_are_refused(path: str) -> None:
    assert write_refusal(path) is not None


def test_a_python_tree_uses_the_python_allowlist(tmp_path: Path) -> None:
    t = tree(tmp_path, {**UV, "src/app/__init__.py": b"x = 1\n", "conftest.py": b""})
    assert t.ecosystem == "uv"
    t.write("src/app/__init__.py", b"x = 2\n", before_sha256=t.base_sha256("src/app/__init__.py"))
    with pytest.raises(PolicyError, match="protected"):
        t.write("conftest.py", b"import os\n", before_sha256=t.base_sha256("conftest.py"))


def test_an_npm_tree_keeps_the_npm_allowlist(tmp_path: Path) -> None:
    t = tree(tmp_path, {"package.json": b"{}", "package-lock.json": b"{}", "tool.py": b""})
    assert t.ecosystem == "npm"
    with pytest.raises(PolicyError, match="not a JS/TS"):
        t.write("tool.py", b"x = 1\n", before_sha256=t.base_sha256("tool.py"))


def test_refused_edits_follow_the_tree_policy(tmp_path: Path) -> None:
    t = tree(tmp_path, {**UV, "app.py": b"x = 1\n"})

    def no_check() -> CheckResult:
        raise AssertionError("not called")

    calls = [
        ToolCall("1", "edit_file", {"path": "app.py", "old_string": "1", "new_string": "2"}),
        ToolCall("2", "edit_file", {"path": "conftest.py", "old_string": "a", "new_string": "b"}),
    ]
    budget = Budget(max_usd=1, max_llm_calls=5, max_tool_calls=5, worst_case_call_usd=0.1)
    batch = run_tool_batch(1, calls, tree=t, run_check=no_check, budget=budget, tag_nonce="n0nce")
    assert batch.refused == ["conftest.py"]  # app.py is an ordinary edit here, not a refused one
    assert tool_executor.refused_edit("edit_file", {"path": "app.py"}) == "app.py"  # npm's policy refuses .py


def test_read_file_and_search_reach_site_packages_read_only(tmp_path: Path) -> None:
    repo, snap = tmp_path / "repo", tmp_path / "snap"
    t = tree(repo, {**UV, "app.py": b"import httpx\n"})
    (snap / "site-packages" / "httpx").mkdir(parents=True)
    (snap / "site-packages" / "httpx" / "_api.py").write_text("def get(url, *, follow_redirects=False): ...\n")
    t.deps_snapshot = snap
    assert b"follow_redirects" in t.read("site-packages/httpx/_api.py").content
    hits = code_search.search(t, "follow_redirects")
    assert hits.startswith("site-packages/httpx/_api.py:1:")
    with pytest.raises(PolicyError):
        t.write("site-packages/httpx/_api.py", b"", before_sha256=None)


def test_npm_search_still_skips_the_snapshot(tmp_path: Path) -> None:
    t = tree(tmp_path / "repo", {"package.json": b"{}", "package-lock.json": b"{}"})
    (tmp_path / "snap" / "node_modules" / "x").mkdir(parents=True)
    (tmp_path / "snap" / "node_modules" / "x" / "i.js").write_text("needle\n")
    t.deps_snapshot = tmp_path / "snap"
    assert code_search.search(t, "needle") == "no matches"


@pytest.mark.parametrize("path", ["src/app/evil.pth", "sitecustomize.py", "lib/usercustomize.py"])
def test_interpreter_start_up_files_are_refused_as_protected(path: str) -> None:
    assert "protected" in (write_refusal(path) or "")
