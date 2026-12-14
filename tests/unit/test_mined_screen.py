"""Mined cases, offline: parsing recorded GitHub responses and every screening rule. No network."""

import json
from pathlib import Path
from typing import Any

import pytest

from ddra.bench.real.mined import node_image, repo_screen, versions
from ddra.bench.real.mined.files import Changed, is_test, split_fix
from ddra.bench.real.mined.gh import Gh, GhError, NotFoundError, cache_key
from ddra.bench.real.mined.pr import parse
from ddra.bench.real.mined.screen import first_pass

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mined"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


def nodes() -> list[dict[str, Any]]:
    return list(fixture("search_page.json")["data"]["search"]["nodes"])


def test_parse_reads_a_recorded_search_node() -> None:
    pr = parse(nodes()[0])
    assert pr is not None
    assert (pr.key, pr.author, pr.license, pr.language, pr.total_commits) == (
        "example/good#1", "dependabot", "MIT", "TypeScript", 2)  # fmt: skip
    assert [(c.author, c.checks) for c in pr.commits] == [("dependabot[bot]", "FAILURE"), ("alice", "SUCCESS")]
    assert parse(nodes()[-1]) is None  # an issue hit, not a PR


@pytest.mark.parametrize(
    ("index", "reason"),
    [
        (0, ""),
        (1, "1 commits"),
        (2, "licence GPL-3.0 not allowed"),
        (3, "a merge commit in the PR"),
        (4, "bump commit checks SUCCESS, not failed"),
        (5, ""),  # Renovate, ERROR on the bump counts as failed
        (6, "later commits by a bot or an unlinked author"),
    ],
)
def test_first_pass_on_recorded_nodes(index: int, reason: str) -> None:
    pr = parse(nodes()[index])
    assert pr is not None
    got = first_pass(pr)
    assert got.startswith(reason) if reason else got == ""


def test_first_pass_rules_beyond_the_fixture() -> None:
    node = nodes()[0]
    good = parse(node)
    assert good is not None
    human_author = parse(node | {"author": {"login": "alice"}})
    assert human_author is not None
    assert "not a dependency bot" in first_pass(human_author)
    not_js = parse(node | {"repository": node["repository"] | {"primaryLanguage": {"name": "Go"}}})
    assert not_js is not None
    assert first_pass(not_js) == "primary language Go"
    partial = parse(node | {"commits": node["commits"] | {"totalCount": 12}})  # more commits than fetched
    assert partial is not None
    assert first_pass(partial) == "12 commits"
    no_checks = json.loads(json.dumps(node))
    no_checks["commits"]["nodes"][0]["commit"]["statusCheckRollup"] = None  # a human pushed before CI reported
    unchecked = parse(no_checks)
    assert unchecked is not None
    assert first_pass(unchecked) == ""
    pending = json.loads(json.dumps(no_checks))
    pending["commits"]["nodes"][0]["commit"]["statusCheckRollup"] = {"state": "PENDING"}
    still_pending = parse(pending)
    assert still_pending is not None
    assert first_pass(still_pending) == "bump commit checks PENDING, not failed"
    final_unchecked = json.loads(json.dumps(node))
    final_unchecked["commits"]["nodes"][1]["commit"]["statusCheckRollup"] = None
    unchecked_fix = parse(final_unchecked)
    assert unchecked_fix is not None
    assert first_pass(unchecked_fix) == ""
    final_red = dict(node)
    final_red["commits"] = json.loads(json.dumps(node["commits"]).replace('"SUCCESS"', '"FAILURE"'))
    red = parse(final_red)
    assert red is not None
    assert first_pass(red) == "final commit checks FAILURE, not passed"


def test_versions_from_titles_and_manifest_patch() -> None:
    patch = fixture("compare_bump.json")["files"][0]["patch"]
    assert versions.parse("chore(deps): bump got from 11.8.6 to 14.4.1 in /app", "") == versions.Bump(
        "got", "11.8.6", "14.4.1")  # fmt: skip
    assert versions.parse("Bump @types/node from 18.0.0 to 20.1.0", "") == versions.Bump(
        "@types/node", "18.0.0", "20.1.0")  # fmt: skip
    assert versions.parse("fix(deps): update dependency got to v14", patch) == versions.Bump("got", "11.8.6", "14.4.1")
    assert versions.parse("fix(deps): update dependency got to v14", "") is None  # old version unknown
    assert versions.parse("Bump the npm_and_yarn group across 1 directory with 3 updates", patch) is None


def test_test_files_and_fix_split() -> None:
    assert is_test("test/a.js")
    assert is_test("src/__tests__/a.ts")
    assert is_test("src/a.spec.ts")
    assert not is_test("src/testing.ts")
    assert not is_test("src/contest.js")
    changed = repo_screen.changed(fixture("compare_fix.json")["files"])
    split = split_fix(changed, "")
    assert split == split_fix(changed, "")
    assert split.source == ("src/fetch.ts",)
    assert split.tests == ("test/fetch.test.ts", "test/__snapshots__/fetch.test.ts.snap")
    assert split.problems == ()


@pytest.mark.parametrize(
    ("files", "problem"),
    [
        ([Changed("src/a.ts", "modified"), Changed("package.json", "modified")], "manifest or lockfile"),
        ([Changed("src/a.ts", "removed")], "a patch can only write files"),
        ([Changed("dist/index.js", "modified")], "generated output"),
        ([Changed("src/a.vue", "modified")], "may not write"),
        ([Changed(".github/workflows/ci.yml", "modified"), Changed("src/a.ts", "modified")], "may not write"),
        ([Changed("jest.config.js", "modified"), Changed("src/a.ts", "modified")], "may not write"),
        ([Changed("test/setup.js", "modified"), Changed("src/a.ts", "modified")], "test harness"),
        ([Changed("test/a.test.js", "modified")], "tests only"),
        ([Changed("other/src/a.ts", "modified")], "outside the npm project"),
    ],
)
def test_fix_split_problems(files: list[Changed], problem: str) -> None:
    project = "app" if files[0].path.startswith("other/") else ""
    assert any(problem in p for p in split_fix(files, project).problems)


def test_renamed_file_counts_as_a_deletion() -> None:
    changed = repo_screen.changed([{"filename": "src/b.ts", "status": "renamed", "previous_filename": "src/a.ts"}])
    assert any("removed src/a.ts" in p for p in split_fix(changed, "").problems)


def test_bump_shape() -> None:
    shape = repo_screen.bump_shape(fixture("compare_bump.json")["files"])
    assert isinstance(shape, repo_screen.BumpShape)
    assert (shape.lockfile, shape.project_dir) == ("npm", "")
    sub = repo_screen.bump_shape([{"filename": "web/package.json"}, {"filename": "web/yarn.lock"}])
    assert isinstance(sub, repo_screen.BumpShape)
    assert (sub.lockfile, sub.project_dir) == ("yarn", "web")
    assert repo_screen.bump_shape([{"filename": "package.json"}, {"filename": "pnpm-lock.yaml"}]) == (
        "bump changes pnpm-lock.yaml")  # fmt: skip
    assert repo_screen.bump_shape([{"filename": "package.json"}]) == "bump changes 0 npm/yarn lockfiles"
    extra = repo_screen.bump_shape([{"filename": "package.json"}, {"filename": "package-lock.json"},
                                    {"filename": ".github/workflows/ci.yml"}])  # fmt: skip
    assert isinstance(extra, str)
    assert "more than its package.json" in extra


@pytest.mark.parametrize(
    ("pkg", "problem"),
    [
        ({"scripts": {"test": "jest"}}, ""),
        ({"scripts": {}}, "no test script"),
        ({"scripts": {"test": 'echo "Error: no test specified" && exit 1'}}, "no test script"),
        ({"scripts": {"test": "jest"}, "packageManager": "yarn@4.1.0"}, "packageManager yarn@4.1.0"),
        ({"scripts": {"test": "jest"}, "packageManager": "yarn@1.22.22"}, ""),
        ({"scripts": {"test": "jest"}, "packageManager": "pnpm@9.0.0"}, "packageManager pnpm@9.0.0"),
        ({"scripts": {"test": "karma start"}}, "browser, database or service"),
        ({"scripts": {"test": "jest"}, "devDependencies": {"mongodb-memory-server": "1"}}, "browser, database"),
        ({"scripts": {"test": "vitest"}, "dependencies": {"better-sqlite3": "12"}}, "needs its install script"),
    ],
)
def test_package_problems(pkg: dict[str, Any], problem: str) -> None:
    got, _ = repo_screen.package_problems(json.dumps(pkg))
    assert problem in got if problem else got == ""


def test_package_json_from_recorded_contents() -> None:
    import base64

    text = base64.b64decode(fixture("contents_package_json.json")["content"]).decode()
    assert repo_screen.package_problems(text) == ("", "tsc && jest")
    assert repo_screen.engines_node(text) == ">=18"


def test_node_image_choice() -> None:
    assert node_image.major_of("v18.17.0\n") == 18
    assert node_image.major_of("lts/iron") == 20
    assert node_image.major_of(">=16.0.0 <21") == 16
    assert (
        node_image.from_ci("      - uses: actions/setup-node@v4\n        with:\n          node-version: 20.x\n") == 20
    )
    assert node_image.from_ci("    strategy:\n      matrix:\n        node-version: [18.x, 20.x, 22.x]\n") == 22
    assert node_image.from_ci("node-version:\n  - 16\n  - '18'\n") == 18
    assert node_image.choose("20\n", 22, ">=14") == (20, ".nvmrc 20")
    assert node_image.choose(None, 22, ">=14") == (22, "CI node-version")
    assert node_image.choose(None, None, ">=14") == (14, "engines.node >=14")
    assert node_image.image_for(22) == node_image.PINNED[22]
    assert node_image.image_for(19) == node_image.PINNED[20]  # odd major -> next pinned LTS
    assert node_image.image_for(None) == node_image.PINNED[20]
    assert node_image.image_for(26) is None


def test_gh_refuses_writes_and_serves_the_cache(tmp_path: Path) -> None:
    gh = Gh(tmp_path, offline=True)
    with pytest.raises(GhError, match="refused REST path"):
        gh.rest("user/starred/o/r")
    with pytest.raises(GhError, match="refused REST path"):
        gh.rest("repos/o/r/contents/x?ref=a;rm -rf")
    with pytest.raises(GhError, match="mutation"):
        gh.graphql('mutation { addStar(input: {starrableId: "x"}) { clientMutationId } }', {})
    with pytest.raises(GhError, match="offline"):
        gh.rest("repos/o/r/pulls/1")
    key = cache_key("rest", "repos/o/r/pulls/1")
    (tmp_path / key[:2]).mkdir()
    (tmp_path / key[:2] / f"{key}.json").write_text('{"number": 1}')
    assert gh.rest("repos/o/r/pulls/1") == {"number": 1}
    missing = cache_key("rest", "repos/o/r/contents/.nvmrc?ref=a")
    (tmp_path / missing[:2]).mkdir(exist_ok=True)
    (tmp_path / missing[:2] / f"{missing}.json").write_text('{"__not_found__": "HTTP 404"}')
    with pytest.raises(NotFoundError):
        gh.rest("repos/o/r/contents/.nvmrc?ref=a")
    assert gh.calls == 0
