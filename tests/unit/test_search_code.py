import threading
import time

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
