import threading
import time
from pathlib import Path

import pytest

from ddra.agent.code_search import MAX_PATTERN_LEN
from ddra.agent.tool_executor import execute
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.checks import CheckResult

# Each of these backtracks for minutes (or hours) in Python's `re` on a 2,000-character line.
CATASTROPHIC = [".*.*.*z", ".*.*.*.*.*.*.*.*\x01", "a*a*a*a*a*a*a*a*b", "(a+)+$", "(a|aa)+c", r"(\w+\s?)+$"]


def _tree(files: dict[str, bytes]) -> CanonicalTree:
    return CanonicalTree({p: BaseFile(c, sha256(c), False) for p, c in files.items()}, {})


def _search(tree: CanonicalTree, pattern: str) -> tuple[str, bool]:
    res = execute("search_code", {"pattern": pattern}, tree, lambda: CheckResult(0, "", 0, False))
    return res.content, res.is_error


@pytest.mark.parametrize("pattern", CATASTROPHIC)
def test_catastrophic_pattern_on_long_lines_returns_fast_and_other_threads_run(pattern: str) -> None:
    lockfile = b'"integrity": "sha512-' + b"a" * 1_980 + b'"\n'
    tree = _tree({"package-lock.json": lockfile * 200, "src/a.js": b"x" * 2_000 + b"\n"})
    ticks = 0
    stop = threading.Event()

    def count() -> None:
        nonlocal ticks
        while not stop.is_set():
            ticks += 1
            time.sleep(0.01)

    other = threading.Thread(target=count)
    other.start()
    start = time.monotonic()
    try:
        _, is_error = _search(tree, pattern)
    finally:
        elapsed = time.monotonic() - start
        stop.set()
        other.join()
    assert elapsed < 3
    assert not is_error
    assert ticks >= elapsed / 0.01 / 4  # the other thread was not starved of the GIL


@pytest.mark.parametrize("pattern", [r"(.)\1", r"(?P<n>x)(?P=n)", "foo(?=bar)", "(?<!a)b", "(?!x)y"])
def test_backtracking_only_features_are_a_tool_error(pattern: str) -> None:
    out, is_error = _search(_tree({"a.js": b"foobar\n"}), pattern)
    assert is_error
    assert "RE2" in out


def test_long_pattern_is_refused() -> None:
    out, is_error = _search(_tree({"a.js": b"x\n"}), "x" * (MAX_PATTERN_LEN + 1))
    assert is_error
    assert "longer than" in out


def test_regex_search_still_works() -> None:
    out, is_error = _search(_tree({"src/a.js": b"yaml.safeLoad(t)\nyaml.load(t)\n"}), r"yaml\.(safe)?[Ll]oad")
    assert not is_error
    assert out.splitlines() == ["src/a.js:1: yaml.safeLoad(t)", "src/a.js:2: yaml.load(t)"]


def test_only_the_start_of_a_long_line_is_searched_and_shown() -> None:
    out, _ = _search(_tree({"a.js": b"x" * 2_500 + b"needle\nneedle " + b"y" * 500 + b"\n"}), "needle")
    assert out.splitlines() == ["a.js:2: needle " + "y" * 193]


def test_search_stops_at_the_time_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ddra.agent.code_search.SEARCH_BUDGET_S", -1.0)
    out, _ = _search(_tree({"a.js": b"x\n"}), "x")
    assert "results incomplete" in out


def _list(tree: CanonicalTree, directory: str) -> tuple[str, bool]:
    res = execute("list_files", {"directory": directory}, tree, lambda: CheckResult(0, "", 0, False))
    return res.content, res.is_error


def test_list_files_lists_dot_directories_and_refuses_leaving_the_repo() -> None:
    tree = _tree({".github/workflows/ci.yml": b"x", "github/other.js": b"y", "src/a.js": b"z"})
    assert _list(tree, ".github") == (".github/workflows/ci.yml", False)
    assert _list(tree, "./.github/") == (".github/workflows/ci.yml", False)
    assert _list(tree, ".")[0].splitlines() == [".github/workflows/ci.yml", "github/other.js", "src/a.js"]
    out, is_error = _list(tree, "..")
    assert is_error
    assert "escapes" in out


def test_list_files_and_long_results_say_when_they_are_cut() -> None:
    tree = _tree({f"src/f{i:03}.js": b"x" for i in range(503)} | {"big.js": b"a" * 50_000})
    assert _list(tree, "src")[0].endswith("(3 more files not listed; list a subdirectory)")
    res = execute("read_file", {"path": "big.js"}, tree, lambda: CheckResult(0, "", 0, False))
    assert res.content.endswith("(result cut: 10000 more characters not shown)")


@pytest.mark.parametrize("name", ["src/a\\b.js", "src/tab\t.js", "src/zero\u200bwidth.js", "node_modules2/../x.js"])
def test_a_file_with_a_refused_name_does_not_end_the_search(name: str) -> None:
    """One such file in the repo used to fail every search with PolicyError."""
    tree = _tree({name: b"needle\n", "src/ok.js": b"needle\n"})
    content, is_error = _search(tree, "needle")
    assert not is_error
    assert content.splitlines() == ["src/ok.js:1: needle", "(1 files not searched: their paths cannot be read)"]
    content, is_error = _search(tree, "nowhere")
    assert not is_error
    assert content.startswith("no matches\n(1 files")


def test_a_repo_folder_named_like_the_dependency_folder_does_not_end_the_search(tmp_path: Path) -> None:
    tree = _tree({"Node_Modules/x.js": b"needle\n", "src/ok.js": b"needle\n"})
    tree.deps_snapshot = tmp_path  # installed: a read there misses the repo's own file
    content, is_error = _search(tree, "needle")
    assert not is_error
    assert content.startswith("src/ok.js:1: needle")


def test_a_repo_path_that_is_something_else_among_the_installed_files_is_skipped(tmp_path: Path) -> None:
    """A file there where the repo has a folder, and a folder there where the repo has a file."""
    (tmp_path / "six.js").write_text("installed\n")
    (tmp_path / "pkg").mkdir()
    tree = _tree({"node_modules/six.js/x.js": b"needle\n", "node_modules/pkg": b"needle\n", "src/ok.js": b"needle\n"})
    tree.deps_snapshot = tmp_path
    content, is_error = _search(tree, "needle")
    assert not is_error
    assert content.splitlines() == ["src/ok.js:1: needle", "(2 files not searched: their paths cannot be read)"]
