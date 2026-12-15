"""Mined cases, offline: the miner end to end over recorded responses served by a fake `gh`. No network."""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from ddra.bench.real.mined import record
from ddra.bench.real.mined.commit_hits import humans, pr_ref
from ddra.bench.real.mined.gh import Gh, NotFoundError
from ddra.bench.real.mined.mine import mine
from ddra.bench.real.mined.queries import pr_search, pulls_query, search_path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mined"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


class FakeGh(Gh):
    """Serves recorded responses by request; anything else is a 404. Counts requests by kind."""

    def __init__(self, rest: dict[str, Any], pulls: list[dict[str, Any]]) -> None:
        super().__init__(Path("/nonexistent"), offline=True)
        self.responses = rest
        # The search query no longer asks for check states: the fake strips them and serves them per commit.
        self.states = {
            (p["repository"]["nameWithOwner"], n["commit"]["oid"]): (n["commit"].get("statusCheckRollup") or {})
            for p in pulls
            for n in p["commits"]["nodes"]
        }
        stripped = json.loads(json.dumps(pulls))
        for p in stripped:
            for n in p["commits"]["nodes"]:
                n["commit"].pop("statusCheckRollup", None)
        self.pulls = {(p["repository"]["nameWithOwner"], p["number"]): p for p in stripped}
        self.asked: list[str] = []

    def rest(self, path: str) -> Any:
        self.asked.append(path)
        if path.startswith("search/commits"):
            return fixture("commit_search.json") if "page=1" in path else {"items": []}
        if path not in self.responses:
            raise NotFoundError(path)
        return self.responses[path]

    def graphql(self, query: str, variables: dict[str, Any]) -> Any:
        self.asked.append("graphql")
        data: dict[str, Any] = {}
        if "search(type: ISSUE" in query:
            assert variables["q"].startswith("is:pr is:merged author:app/dependabot")
            nodes = [self.pulls[k] for k in sorted(self.pulls)] + [{}]
            return {"data": {"search": {"pageInfo": {"hasNextPage": False}, "nodes": nodes}}}
        for i, (owner, name, sha) in enumerate(
            re.findall(r'repository\(owner: "([^"]+)", name: "([^"]+)"\) \{ object\(oid: "([0-9a-f]+)"\)', query)
        ):
            self.asked.append(f"checks {sha[:4]}")
            data[f"c{i}"] = {"object": {"statusCheckRollup": self.states.get((f"{owner}/{name}", sha)) or None}}
        refs = re.findall(r'repository\(owner: "([^"]+)", name: "([^"]+)"\) \{ pullRequest\(number: (\d+)', query)
        for i, (owner, name, number) in enumerate(refs):
            data[f"p{i}"] = {"pullRequest": self.pulls.get((f"{owner}/{name}", int(number)))}
        return {"data": data}


def recorded() -> FakeGh:
    nodes = fixture("search_page.json")["data"]["search"]["nodes"]
    b, f, p = "b" * 40, "f" * 40, "0" * 40
    rest = {
        f"repos/example/good/compare/{p}...{b}": fixture("compare_bump.json"),
        f"repos/example/good/compare/{b}...{f}": fixture("compare_fix.json"),
        f"repos/example/good/contents/package.json?ref={b}": fixture("contents_package_json.json"),
    }
    return FakeGh(rest, [n for n in nodes if "number" in n])


def test_commit_hits() -> None:
    items = fixture("commit_search.json")["items"]
    assert [pr_ref(i) for i in items] == [("example/good", 1), None, None, ("example/good", 1)]
    assert humans(items[0]["commit"]["message"]) == ["Alice"]


def test_search_path_and_pulls_query_are_safe() -> None:
    path = search_path("dependabot[bot]", "@types/node", 2)
    assert path.startswith("search/commits?q=author%3Adependabot%5Bbot%5D%20%22Co-authored-by%22")
    assert "page=2" in path
    assert " " not in path
    query = pulls_query([("o/r", 3), ("o2/r.js", 4)])
    assert 'p1: repository(owner: "o2", name: "r.js") { pullRequest(number: 4)' in query
    with pytest.raises(ValueError, match="bad PR reference"):
        pulls_query([('o/r") { x } #', 1)])


def test_search_dates_and_any_package() -> None:
    assert "author-date%3A%3E%3D2023-01-01" in search_path("dependabot[bot]", "got", 1)
    window = search_path("renovate[bot]", "*", 1, "2026-11-01..2026-11-07")
    assert "%22update%20dependency%22%20author-date%3A2026-11-01..2026-11-07" in window
    assert pr_search("dependabot[bot]", "got", "2026-01-01").endswith('"bump got from" in:title merged:>=2026-01-01')
    for bad in ("2026-1-1", "2026-01-01..", "x OR y", "2026-01-01 repo:a/b"):
        with pytest.raises(ValueError, match="since must be"):
            search_path("dependabot[bot]", "got", 1, bad)


def test_mine_picks_screens_and_resumes(tmp_path: Path) -> None:
    out = tmp_path / "candidates.jsonl"
    gh = recorded()
    stats = mine(gh, out, packages=("got",), bots=("dependabot[bot]",), log=lambda _: None)
    cands = record.load(out)
    assert [c.key for c in cands] == ["example/good#1"]  # the one PR the hits name with a human co-author
    good = cands[0]
    assert (good.status, good.package, good.old_version, good.new_version, good.lockfile) == (
        "picked", "got", "11.8.6", "14.4.1", "npm")  # fmt: skip
    assert (good.bump_sha, good.fix_sha, good.parent_sha) == ("b" * 40, "f" * 40, "0" * 40)
    assert good.fix_source == ["src/fetch.ts"]
    assert good.test_script == "tsc && jest"
    assert good.node == "engines.node >=18"
    assert good.image.startswith("node:18-bullseye@sha256:")
    assert good.task_id == "mined__example__good__1"
    assert good.reason_code == ""
    assert f"repos/example/good/commits/{'b' * 40}/check-runs?per_page=100" in gh.asked  # 404 here: kept
    assert (stats.seen, stats.screened, stats.picked) == (1, 1, 1)
    again = recorded()
    assert mine(again, out, packages=("got",), bots=("dependabot[bot]",), log=lambda _: None).seen == 0
    assert "graphql" not in again.asked  # nothing new to read: resumed from the file
    assert record.load(out) == cands


def test_mine_yield_screens_write_reason_codes(tmp_path: Path) -> None:
    out = tmp_path / "candidates.jsonl"
    gh = recorded()
    gh.responses[f"repos/example/good/commits/{'b' * 40}/check-runs?per_page=100"] = {
        "check_runs": [{"name": "lint", "conclusion": "failure"}, {"name": "test", "conclusion": "success"}]
    }
    mine(gh, out, packages=("got",), bots=("dependabot[bot]",), log=lambda _: None)
    (cand,) = record.load(out)
    assert (cand.status, cand.reason_code) == ("skipped", "bump_failure_not_test")
    assert cand.reason.startswith("bump_failure_not_test: only non-test checks failed on the bump: ['lint']")
    assert cand.package == "got"  # the facts gathered so far are kept


def test_mine_caps_picks_per_repo(tmp_path: Path) -> None:
    out = tmp_path / "candidates.jsonl"
    for n in (100, 101):
        record.append(out, record.Candidate(key=f"example/good#{n}", status="picked", reason="", stage="repo",
                                            repo="example/good", pr=n))  # fmt: skip
    mine(recorded(), out, packages=("got",), bots=("dependabot[bot]",), log=lambda _: None)
    last = record.load(out)[-1]
    assert (last.key, last.status, last.reason) == ("example/good#1", "skipped", "repo already has 2 picks")


def test_check_states_are_read_only_for_prs_whose_shape_passed() -> None:
    from ddra.bench.real.mined.mine import with_checks
    from ddra.bench.real.mined.pr import parse
    from ddra.bench.real.mined.screen import first_pass

    gh = recorded()
    nodes = [gh.pulls[k] for k in sorted(gh.pulls)]
    prs = [pr for n in nodes if (pr := parse(n)) is not None]
    assert all(c.checks == "" for pr in prs for c in pr.commits)
    filled = {pr.key: pr for pr in with_checks(gh, prs)}
    asked = [a for a in gh.asked if a.startswith("checks")]
    # rules before the check states pass for: good (b, f), green (3, 4), renovated (5, 6); not gpl (licence)
    assert sorted(asked) == sorted(f"checks {c * 4}" for c in "bf3456")
    assert first_pass(filled["example/green#5"]) == "bump commit checks SUCCESS, not failed"
    assert first_pass(filled["example/good#1"]) == ""
    assert filled["example/one-commit#2"].commits[0].checks == ""  # not asked


def test_mine_from_pr_search(tmp_path: Path) -> None:
    out = tmp_path / "candidates.jsonl"
    gh = recorded()
    stats = mine(gh, out, packages=("got",), bots=("dependabot[bot]",), log=lambda _: None, source="prs")
    cands = {c.key: c for c in record.load(out)}
    assert stats.seen == 7  # every PR node of the page, not only co-authored ones
    assert cands["example/good#1"].status == "picked"
    assert cands["example/green#5"].reason == "bump commit checks SUCCESS, not failed"
    assert cands["example/one-commit#2"].reason == "1 commits"
    assert not any(a.startswith("search/commits") for a in gh.asked)
