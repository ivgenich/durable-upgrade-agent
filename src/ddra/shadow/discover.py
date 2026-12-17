"""Discovery: search GitHub for new failing Dependabot PRs, screen them, and return a frozen "case" record for each.

Read-only: GraphQL queries (never a mutation) and REST GETs through the miner's `gh` client (ddra.bench.real.mined.gh),
which paces requests and backs off on 403/429 rate limits. Its cache goes to a fresh folder per pass, because an
open PR changes from one night to the next. Nothing here clones or runs repository code.

Order of work, all fixed before any repair: search each language and time slice (filters.windows), first screen on
the search data, skip a repository that already has a case in the ledger (any PR, any earlier pass), at most one PR
per repository (the lowest in hash order), head check state, then the per-PR REST screen (a failed test job on head,
bump shape, package.json, node image) for at most `max_screen` PRs in hash order.
"""

import dataclasses
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from ddra.bench.provenance import code_version
from ddra.bench.real.mined import mine, node_image, repo_screen, versions, yield_screens
from ddra.bench.real.mined.gh import Gh, GhError
from ddra.bench.real.mined.queries import checks_query
from ddra.shadow import failed_tests, filters
from ddra.shadow.filters import OpenPr
from ddra.shadow.ledger import CaseRecord, case_id

MAX_PAGES = 20  # 50 hits a page: GitHub search stops at 1,000
CHECKS_PER_QUERY = 20
REPO_IN_LEDGER = "repository already has a case in the ledger"

SEARCH = """query($q: String!, $after: String) {
  search(type: ISSUE, query: $q, first: 50, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest {
      number title url createdAt state isDraft baseRefName
      author { login }
      repository { nameWithOwner isFork isArchived licenseInfo { spdxId } primaryLanguage { name } }
      commits(first: 5) { totalCount nodes { commit {
        oid parents(first: 2) { nodes { oid } } author { user { login } } } } }
    } }
  }
}
"""


@dataclasses.dataclass
class PassStats:
    queries: list[str] = dataclasses.field(default_factory=list)
    seen: int = 0
    screened: int = 0  # reached the per-PR REST screen
    registered: int = 0
    reasons: Counter[str] = dataclasses.field(default_factory=Counter)

    def as_dict(self, max_screen: int, at: str) -> dict[str, Any]:
        return {"at": at, "queries": self.queries, "seen": self.seen, "screened": self.screened,
                "registered": self.registered, "max_screen": max_screen, "reasons": dict(self.reasons.most_common()),
                "code_version": code_version()}  # fmt: skip


def search(gh: Gh, query: str) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    after: str | None = None
    for _ in range(MAX_PAGES):
        page = gh.graphql(SEARCH, {"q": query, "after": after})
        found = (page.get("data") or {}).get("search") or {}
        nodes += [n for n in found.get("nodes") or [] if n]
        info = found.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            break
        after = info.get("endCursor")
    return nodes


def head_states(gh: Gh, prs: list[OpenPr]) -> dict[str, str]:
    """PR key -> combined check state of its head commit, read now (search's status can lag)."""
    refs = [(pr.repo, pr.commits[-1].sha) for pr in prs]
    states: dict[str, str] = {}
    for start in range(0, len(refs), CHECKS_PER_QUERY):
        batch = refs[start : start + CHECKS_PER_QUERY]
        data = gh.graphql(checks_query(batch), {}).get("data") or {}
        for i, (repo, sha) in enumerate(batch):
            obj = (data.get(f"c{i}") or {}).get("object") or {}
            states[f"{repo}@{sha}"] = str((obj.get("statusCheckRollup") or {}).get("state") or "")
    return {pr.key: states.get(f"{pr.repo}@{pr.commits[-1].sha}", "") for pr in prs}


def rest_screen(gh: Gh, pr: OpenPr, now: str) -> CaseRecord | str:
    """The per-PR screen: a failed test job on head (failed_tests), then the miner's bump-shape, package.json and
    node rules. A record, or why not."""
    base, head = pr.commits[0].parents[0], pr.commits[-1].sha
    runs = failed_tests.read_runs(gh, pr.repo, head)  # one request (up to 3), before the compare and file reads
    if reason := failed_tests.no_failed_test_job(runs):
        return reason
    bump_files = gh.rest(f"repos/{pr.repo}/compare/{base}...{head}").get("files") or []
    shape = repo_screen.bump_shape(bump_files)
    if isinstance(shape, str):
        return shape
    found = versions.parse(pr.title, shape.manifest_patch)
    if found is None:
        return "title names no single package"
    prefix = f"{shape.project_dir}/" if shape.project_dir else ""
    package_json = mine._text(gh, pr.repo, f"{prefix}package.json", head) or ""
    problem, _test = repo_screen.package_problems(package_json)
    if problem:
        return problem
    if reason := yield_screens.typecheck_only_script(package_json):
        return reason
    nvmrc = mine._text(gh, pr.repo, f"{prefix}.nvmrc", head) or mine._text(gh, pr.repo, ".nvmrc", head)
    nvmrc = nvmrc or mine._text(gh, pr.repo, ".node-version", head)
    ci = None if nvmrc else mine._ci_major(gh, pr.repo, head)
    major, _why = node_image.choose(nvmrc, ci, repo_screen.engines_node(package_json))
    if node_image.image_for(major) is None:
        return f"node {major}: no pinned image"
    return CaseRecord(
        case_id=case_id(pr.repo, pr.number, head),
        ecosystem=shape.lockfile,  # type: ignore[arg-type]  # bump_shape: "npm" | "yarn"
        repo=pr.repo,
        pr=pr.number,
        base_sha=base,
        head_sha=head,
        package=found.package,
        from_version=found.old_version,
        to_version=found.new_version,
        failing_checks=filters.failing_checks(runs),
        licence=pr.license or None,
        pr_url=pr.url,
        discovered_at=now,
    )


def discover(gh: Gh, *, now: datetime | None = None, hours: int = 24, slice_hours: int = 6, max_screen: int = 60,
             known: set[str] | frozenset[str] = frozenset(), known_repos: set[str] | frozenset[str] = frozenset(),
             log: Callable[[str], None] = print) -> tuple[list[CaseRecord], PassStats]:  # fmt: skip
    """New cases from the last `hours`. `known` holds owner/repo#pr keys already in the ledger, `known_repos` the
    owner/repo names with any case in it: both are skipped (repository names compare without case)."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    stats = PassStats()
    prs: dict[str, OpenPr] = {}
    seen: set[str] = set()  # PRs met in this pass (the slices and languages can overlap)
    ledger_repos = {r.casefold() for r in known_repos}
    for start, end in filters.windows(now, hours, slice_hours):
        for language in filters.SEARCH_LANGUAGES:
            query = filters.search_query(language, start, end)
            stats.queries.append(query)
            try:
                nodes = search(gh, query)
            except GhError as exc:
                log(f"SKIP query {query}: {exc}"[:300])
                stats.reasons["search failed"] += 1
                continue
            for node in nodes:
                if (pr := filters.parse(node)) is None or pr.key in seen:
                    continue
                seen.add(pr.key)
                stats.seen += 1
                if pr.key in known:
                    stats.reasons["already in the ledger"] += 1
                elif pr.repo.casefold() in ledger_repos:
                    stats.reasons[REPO_IN_LEDGER] += 1
                elif reason := filters.first_screen(pr):
                    stats.reasons[reason.split(":")[0][:60]] += 1
                else:
                    prs[pr.key] = pr
    order = filters.screen_order(list(prs))
    one_per_repo: dict[str, str] = {}
    for key in order:
        one_per_repo.setdefault(prs[key].repo, key)
    stats.reasons["another PR of the same repository came first"] += len(order) - len(one_per_repo)
    chosen = [k for k in order if one_per_repo.get(prs[k].repo) == k]
    try:
        states = head_states(gh, [prs[k] for k in chosen])
    except GhError as exc:
        log(f"STOP: head check states unavailable: {exc}"[:300])
        stats.reasons["head check states unavailable"] += len(chosen)
        return [], stats
    out: list[CaseRecord] = []
    for key in chosen:
        pr = prs[key]
        if reason := filters.head_screen(states.get(key, "")):
            stats.reasons[reason.split(",")[0][:60]] += 1
            continue
        if stats.screened >= max_screen:
            stats.reasons["over the per-pass screen cap"] += 1
            continue
        stats.screened += 1
        try:
            found = rest_screen(gh, pr, stamp)
        except (GhError, KeyError, IndexError, ValueError, AttributeError) as exc:
            found = f"screen error: {type(exc).__name__}"
        if isinstance(found, str):
            stats.reasons[found.split(":")[0][:60]] += 1
            continue
        out.append(found)
        stats.registered += 1
        log(f"CASE {found.case_id} {found.package} {found.from_version} -> {found.to_version} {found.ecosystem}")
    return out, stats
