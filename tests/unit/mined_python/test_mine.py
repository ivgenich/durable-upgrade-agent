"""The Python miner end to end over recorded response shapes (repositories renamed) served by a fake `gh`, with local
git repositories in place of the fetch. No network."""

import itertools
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from ddra.bench.real.mined import record
from ddra.bench.real.mined.gh import Gh, GhError, NotFoundError
from ddra.bench.real.mined.python import funnel, mine, queries, tree
from ddra.bench.real.mined.python.budget import BudgetGh, BudgetSpentError
from tests.unit.mined_python.repos import make_repo

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "mined_python"
B, F, P = "b" * 40, "f" * 40, "0" * 40


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


def copy(src: Path, dest: Path) -> None:
    shutil.copytree(src, dest)


class FakeGh(Gh):
    def __init__(self) -> None:
        super().__init__(Path("/nonexistent"), offline=True)
        self.files = fixture("files.json")
        self.compares = fixture("compares.json")

    def rest(self, path: str) -> Any:
        m = re.fullmatch(r"repos/([^/]+/[^/]+)/compare/([0-9a-f]{40})\.\.\.([0-9a-f]{40})", path)
        if m and m[1] in self.compares:
            return self.compares[m[1]]["bump" if (m[2], m[3]) == (P, B) else "fix"]
        if "/check-runs" in path:
            return {"check_runs": [{"name": "pytest (3.12)", "conclusion": "failure"}]}
        raise NotFoundError(path)

    def graphql(self, query: str, variables: dict[str, Any]) -> Any:
        if "search(type: ISSUE" in query:
            return fixture("search_page.json")
        data: dict[str, Any] = {}
        for i, (owner, name, n) in enumerate(
            re.findall(r'owner: "([^"]+)", name: "([^"]+)"\) \{ pullRequest\(number: (\d+)\)', query)
        ):
            paths = self.files[f"{owner}/{name}#{n}"]
            found = {"totalCount": len(paths), "nodes": [{"path": p} for p in paths]}
            data[f"f{i}"] = {"pullRequest": {"files": found}}
        for i, (repo, sha) in enumerate(re.findall(r'name: "([^"]+)"\) \{ object\(oid: "([0-9a-f]+)"\)', query)):
            state = "SUCCESS" if sha == F or repo == "green" else "FAILURE"
            data[f"c{i}"] = {"object": {"statusCheckRollup": {"state": state}}}
        return {"data": data}


@pytest.fixture
def one_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(queries, "searches", lambda _: iter([("dependabot-uv", "is:pr merged:2026-01-01..2026-06-30")]))


def test_every_pr_gets_one_decision_and_a_rerun_adds_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, one_window: None
) -> None:
    judged: list[str] = []

    def screen(c: record.Candidate, _work: Path) -> record.Candidate:
        judged.append(c.key)
        return c

    monkeypatch.setattr(tree, "screen", screen)
    out = tmp_path / "candidates.jsonl"
    assert mine.mine(FakeGh(), out, tmp_path, round_no=1, log=lambda _: None) == "done"
    found = {c.key: c for c in record.load(out)}
    assert {k: c.reason_code for k, c in found.items()} == {
        "example/gpl#2": "licence",
        "example/bot-only#6": "commit_count",
        "example/npm-side#4": "no_lock_changed",
        "example/group#5": "title",
        "example/green#8": "checks",
        "example/docs#7": "fix_also_edits_docs",
        "example/poetry#3": "only_poetry",
        "example/uv#1": "",
    }
    pick = found["example/uv#1"]
    assert (pick.status, pick.lockfile, pick.package, pick.fix_source, pick.fix_tests) == (
        "picked", "uv", "lib", ["src/app.py"], ["tests/test_app.py"])  # fmt: skip
    assert judged == ["example/uv#1", "example/poetry#3"]  # Poetry's tree is read too, for the count
    assert mine.mine(FakeGh(), out, tmp_path, round_no=1, log=lambda _: None) == "done"
    assert len(record.load(out)) == 8
    text = funnel.table(record.load(out))
    assert "| found | | 8 | |" in text
    assert "| 9 layout | 0 | 1 |  |" in text


def test_a_window_github_does_not_answer_is_reported_not_hidden(tmp_path: Path, one_window: None) -> None:
    class Down(FakeGh):
        def graphql(self, query: str, variables: dict[str, Any]) -> Any:
            raise GhError("HTTP 502")

    logged: list[str] = []
    assert mine.mine(Down(), tmp_path / "c.jsonl", tmp_path, round_no=1, log=logged.append) == "done"
    assert logged[0].startswith("INCOMPLETE dependabot-uv")


def test_the_budget_holds_across_runs(tmp_path: Path) -> None:
    ledger = tmp_path / "requests.log"
    ledger.write_text("a\nb\n")
    gh = BudgetGh(tmp_path, ledger, 3)
    gh._pace(["api", "graphql"])
    with pytest.raises(BudgetSpentError, match="3 of 3"):
        gh._pace(["api", "graphql"])
    assert BudgetGh(tmp_path, ledger, 3).used == 3


def test_searches_cover_the_period_without_overlap() -> None:
    start, end = queries.ROUNDS[1]
    for family in queries.FAMILIES:
        cuts = list(queries.windows(start, end, family.months))
        assert cuts[0][1] == end
        assert cuts[-1][0] == start
        assert all((newer[0] - older[1]).days == 1 for newer, older in itertools.pairwise(cuts))
    assert len(list(queries.searches(1))) == 4 + 8 + 48
    with pytest.raises(ValueError, match="bad PR reference"):
        queries.files_query([('o/r") { x } #', 1)])


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({}, ""),
        ({"poetry.lock": "\n"}, "lockfile_unsupported"),
        ({"package.json": "{}\n"}, "mixed_ecosystem"),
    ],
)
def test_the_tree_screen_uses_the_services_own_checks(tmp_path: Path, change: dict[str, str], code: str) -> None:
    c = make_repo(tmp_path / "r", base_extra=change)
    got = tree.screen(c, tmp_path / "work", fetch=lambda _u, _s, dest: copy(tmp_path / "r", dest))
    assert got.reason_code == code
    assert got.status == ("skipped" if code else "picked")
    if not code:
        assert (got.lockfile, got.old_version, got.new_version) == ("uv", "1.0", "2.0")
    assert not (tmp_path / "work" / c.task_id).exists()


def test_poetry_alone_or_poetry_and_more(tmp_path: Path) -> None:
    c = record.Candidate(key="o/r#1", status="skipped", reason="", stage="repo", repo="o/r", pr=1, lockfile="poetry")
    (tmp_path / "poetry.lock").write_text('[[package]]\nname = "lib"\nversion = "1"\n')
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[tool.poetry.dependencies]\npython = "^3.11"\n')
    assert tree.judge_unsupported(c, tmp_path).reason_code == "only_poetry"
    pyproject.write_text('[tool.poetry.dependencies]\npython = "~3.8.1"\n')
    assert tree.judge_unsupported(c, tmp_path).reason_code == "poetry_and_more"
    pyproject.write_text("")
    (tmp_path / "poetry.lock").write_text('[[package]]\nname = "x"\n[package.source]\ntype = "git"\n')
    assert "not from PyPI" in tree.judge_unsupported(c, tmp_path).reason


def test_a_linked_manifest_or_lock_is_not_read(tmp_path: Path) -> None:
    """A repository's symlink may name a file of this host: its text must not reach the stored reason."""
    c = record.Candidate(key="o/r#1", status="skipped", reason="", stage="repo", repo="o/r", pr=1, lockfile="poetry")
    host, repo = tmp_path / "host.toml", tmp_path / "repo"
    repo.mkdir()
    host.write_text('[project]\nrequires-python = "==3.8.secret"\n[[package]]\nname = "secret"\nsource = "x"\n')
    (repo / "poetry.lock").write_text("")
    (repo / "pyproject.toml").symlink_to(host)
    assert "secret" not in tree.judge_unsupported(c, repo).reason
    (repo / "pyproject.toml").unlink()
    (repo / "poetry.lock").unlink()
    (repo / "poetry.lock").symlink_to(host)
    assert "secret" not in tree.judge_unsupported(c, repo).reason
