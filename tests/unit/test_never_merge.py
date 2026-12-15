"""The service never merges: no file under src/ may contain a GitHub call that can merge a pull request.

Text patterns catch REST paths (`/pulls/{n}/merge`, `/merges`), GraphQL mutations and the merge_method field in any
file type. For Python files the AST is also searched for a bare "merge"/"merges" string, which is how a path built
by joining segments would spell it. Docstrings that merely say "never merge" are prose, not calls, and do not match.
"""

import ast
import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"

MERGE_PATTERNS = {
    "REST merge path": re.compile(r"/merges?\b"),
    "GraphQL mergePullRequest": re.compile(r"\bmergePullRequest\b"),
    "GraphQL enablePullRequestAutoMerge": re.compile(r"\benablePullRequestAutoMerge\b"),
    "GraphQL mergeBranch": re.compile(r"\bmergeBranch\b"),
    "GraphQL enqueuePullRequest (merge queue)": re.compile(r"\benqueuePullRequest\b"),
    "merge_method field": re.compile(r"\bmerge_method\b"),
}
MERGE_SEGMENTS = frozenset({"merge", "merges"})


def _string_segments(tree: ast.AST) -> list[tuple[int, str]]:
    """(line, value) of every string constant that is exactly a merge path segment."""
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.strip("/") in MERGE_SEGMENTS
    ]


def find_merge_calls(text: str, *, python: bool) -> list[str]:
    """Human-readable findings for one file's text; empty when nothing could merge."""
    found = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        found += [
            f"{lineno}: {label}: {line.strip()}" for label, pattern in MERGE_PATTERNS.items() if pattern.search(line)
        ]
    if python:
        found += [f"{lineno}: bare {value!r} string segment" for lineno, value in _string_segments(ast.parse(text))]
    return found


def _source_files() -> list[Path]:
    return sorted(p for p in SRC.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


def test_src_is_scanned() -> None:
    files = _source_files()
    assert any(p.name == "client.py" and p.parent.name == "github" for p in files)


def test_no_file_under_src_can_merge() -> None:
    problems = []
    for path in _source_files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # binary package data cannot hold a call
        problems += [f"{path.relative_to(SRC)}:{f}" for f in find_merge_calls(text, python=path.suffix == ".py")]
    assert problems == [], "merge-capable GitHub calls found:\n" + "\n".join(problems)


@pytest.mark.parametrize(
    "snippet",
    [
        'gh.put(f"/repos/{r}/pulls/{n}/merge")',
        'gh.put(f"/repos/{r}/pulls/{n}/merge", json={})',
        'client.request("PUT", "/repos/" + repo + "/pulls/" + str(n) + "/merge")',
        'gh.post(f"/repos/{repo}/merges", json={"base": "main", "head": "x"})',
        'path = "/".join(["repos", repo, "pulls", str(n), "merge"])',
        'body = {"merge_method": "squash"}',
        'Q = "mutation { mergePullRequest(input: {pullRequestId: $id}) { clientMutationId } }"',
        'Q = "mutation { enablePullRequestAutoMerge(input: $i) { clientMutationId } }"',
        'Q = "mutation { mergeBranch(input: $i) { clientMutationId } }"',
        'Q = "mutation { enqueuePullRequest(input: $i) { clientMutationId } }"',
    ],
)
def test_detector_catches(snippet: str) -> None:
    assert find_merge_calls(snippet, python=True)


@pytest.mark.parametrize(
    "snippet",
    [
        '"""Repair PRs, push one commit per approval, never merge."""',
        'X = """`ok` never means "merge": a human still reviews the PR."""',
        'APPROVED_AWAITING_HUMAN_MERGE = "APPROVED_AWAITING_HUMAN_MERGE"',
        'gh.get(f"/repos/{r}/pulls/{n}")',
        'merged = pull["merged"]',
    ],
)
def test_detector_ignores_prose_and_reads(snippet: str) -> None:
    assert find_merge_calls(snippet, python=True) == []
