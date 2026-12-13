import time

import pytest

from ddra.agent.tool_executor import MAX_PATTERN_LEN, execute, unsafe_regex
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.checks import CheckResult


def _tree(files: dict[str, bytes]) -> CanonicalTree:
    return CanonicalTree({p: BaseFile(c, sha256(c), False) for p, c in files.items()}, {})


def _search(tree: CanonicalTree, pattern: str) -> tuple[str, bool]:
    res = execute("search_code", {"pattern": pattern}, tree, lambda: CheckResult(0, "", 0, False))
    return res.content, res.is_error


@pytest.mark.parametrize("pattern", ["(a+)+$", "(a*)*b", "(a|a)*$", "(a|aa)+c", "((ab)*)+", r"(\w+\s?)+$", r"(.)\1"])
def test_catastrophic_patterns_are_recognised(pattern: str) -> None:
    assert unsafe_regex(pattern)


@pytest.mark.parametrize("pattern", ["safeLoad", r"yaml\.(safe)?[Ll]oad\(", r"require\(['\"]glob['\"]\)", "[(+*]x"])
def test_ordinary_patterns_are_regexes(pattern: str) -> None:
    assert unsafe_regex(pattern) is None


def test_redos_pattern_finishes_fast_as_plain_text() -> None:
    tree = _tree({"src/a.js": b"a" * 5000 + b"!\n" + b"(a+)+$\n"})
    start = time.monotonic()
    out, is_error = _search(tree, "(a+)+$")
    assert time.monotonic() - start < 1
    assert not is_error
    assert out.startswith("(pattern searched as plain text")
    assert "src/a.js:2:" in out
    assert "src/a.js:1:" not in out


def test_long_pattern_is_refused() -> None:
    out, is_error = _search(_tree({"a.js": b"x\n"}), "x" * (MAX_PATTERN_LEN + 1))
    assert is_error
    assert "longer than" in out


def test_regex_search_still_works() -> None:
    out, is_error = _search(_tree({"src/a.js": b"yaml.safeLoad(t)\nyaml.load(t)\n"}), r"yaml\.(safe)?[Ll]oad")
    assert not is_error
    assert out.splitlines() == ["src/a.js:1: yaml.safeLoad(t)", "src/a.js:2: yaml.load(t)"]


def test_search_stops_at_the_time_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ddra.agent.tool_executor.SEARCH_BUDGET_S", -1.0)
    out, _ = _search(_tree({"a.js": b"x\n"}), "x")
    assert "results incomplete" in out
