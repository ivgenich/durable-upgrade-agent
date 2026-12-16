"""Mined cases, offline: parsing recorded GitHub responses and every screening rule. No network."""

import json
from pathlib import Path
from typing import Any

import pytest

from ddra.bench.real.mined import node_image, repo_screen, versions
from ddra.bench.real.mined.files import Changed, is_test, split_fix
from ddra.bench.real.mined.gh import Gh, GhError, NotFoundError, cache_key
from ddra.bench.real.mined.pr import Commit, PullRequest, parse
from ddra.bench.real.mined.screen import Anchor, anchor, first_pass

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
        (3, "no human commit after the bot's"),  # bot, then only a merge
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


def test_a_sha256_repository_is_skipped_not_a_crash() -> None:
    node = json.loads(json.dumps(nodes()[0]))
    for n in node["commits"]["nodes"]:
        n["commit"]["oid"] = n["commit"]["oid"][:1] * 64  # SHA-256 object ids; the checks query accepts SHA-1 only
    pr = parse(node)
    assert pr is not None
    assert first_pass(pr, checks=False) == "commit ids are not SHA-1 (a SHA-256 repository)"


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
    assert is_test("test.js")  # a root test file (geld-cli)
    assert is_test("pkg/tests.ts")
    assert not is_test("latest.js")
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
    assert "more than package.json files" in extra
    workspace = repo_screen.bump_shape([{"filename": "package.json", "patch": "a"}, {"filename": "package-lock.json"},
                                        {"filename": "packages/core/package.json", "patch": "b"}])  # fmt: skip
    assert isinstance(workspace, repo_screen.BumpShape)
    assert workspace.manifest_patch == "a\nb"
    outside = repo_screen.bump_shape([{"filename": "web/yarn.lock"}, {"filename": "api/package.json"}])
    assert isinstance(outside, str)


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


def _commit(sha: str, author: str, parents: tuple[str, ...], checks: str = "") -> Commit:
    return Commit(sha * 40, author, tuple(p * 40 for p in parents), checks)


def _pr(*commits: Commit) -> PullRequest:
    return PullRequest("o/r", 1, "Bump x from 1 to 2", "u", "2025-01-01", "dependabot", "MIT", False, False, 1,
                       "TypeScript", len(commits), commits)  # fmt: skip


def test_anchor_plain_and_update_branch_shapes() -> None:
    plain = anchor(_pr(_commit("b", "dependabot[bot]", ("0",)), _commit("f", "alice", ("b",))))
    assert isinstance(plain, Anchor)
    assert (plain.parent, plain.bump.sha, plain.fix.sha) == ("0" * 40, "b" * 40, "f" * 40)
    # bot, "update branch" merge of main (m1) by anyone, then the human fix: head is the merge
    updated = anchor(_pr(_commit("b", "dependabot[bot]", ("0",)), _commit("m", "github-actions[bot]", ("b", "9")),
                         _commit("f", "alice", ("m",))))  # fmt: skip
    assert isinstance(updated, Anchor)
    assert (updated.parent, updated.bump.sha, updated.fix.sha) == ("9" * 40, "m" * 40, "f" * 40)
    twice = anchor(_pr(_commit("b", "dependabot[bot]", ("0",)), _commit("m", "alice", ("b", "8")),
                       _commit("n", "alice", ("m", "9")), _commit("f", "alice", ("n",))))  # fmt: skip
    assert isinstance(twice, Anchor)
    assert (twice.parent, twice.bump.sha) == ("9" * 40, "n" * 40)


@pytest.mark.parametrize(
    ("commits", "reason"),
    [
        ((("b", "dependabot[bot]", ("0",)), ("h", "alice", ("b",)), ("m", "alice", ("h", "9")), ("f", "alice", ("m",))),
         "a human commit before a merge"),
        ((("b", "dependabot[bot]", ("0",)), ("m", "alice", ("x", "9")), ("f", "alice", ("m",))),
         "a merge commit in the PR that is not a merge of the base branch"),
        ((("b", "dependabot[bot]", ("0",)), ("m", "alice", ("b", "9"))), "no human commit after the bot's"),
        ((("b", "dependabot[bot]", ("0", "9")), ("f", "alice", ("b",))), "a merge commit among the bot's commits"),
        ((("h", "alice", ("0",)), ("f", "alice", ("h",))), "first commit is not the bot's"),
    ],
)  # fmt: skip
def test_anchor_refusals(commits: tuple[tuple[str, str, tuple[str, ...]], ...], reason: str) -> None:
    got = anchor(_pr(*(_commit(*c) for c in commits)))
    assert isinstance(got, str)
    assert got.startswith(reason)


def test_gh_reads_headers_and_honours_retry_after() -> None:
    from ddra.bench.real.mined.gh import backoff_s, split_response

    headers, body = split_response('HTTP/2.0 403 Forbidden\r\nRetry-After: 42\r\nX-Foo: a:b\r\n\r\n{"message": "x"}')
    assert headers == {"retry-after": "42", "x-foo": "a:b"}
    assert body == '{"message": "x"}'
    assert split_response('{"a": 1}') == ({}, '{"a": 1}')
    assert backoff_s(headers, 0, True, 0.0) == 42.0
    reset = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1100"}
    assert backoff_s(reset, 0, True, 1000.0) == 101.0
    assert backoff_s({}, 2, True, 0.0) == 240.0
    assert backoff_s({}, 0, False, 0.0) == 5.0
