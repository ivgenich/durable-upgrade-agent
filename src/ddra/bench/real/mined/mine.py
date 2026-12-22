"""Run the miner: commit search -> the PRs behind the hits (GraphQL, batched) -> first pass -> per-PR REST screen ->
one Candidate per PR in candidates.jsonl.

Deterministic over the HTTP cache (queries in a fixed order, results in GitHub's order, cached forever) and
resumable (PRs already in the output file are skipped).
"""

import base64
import dataclasses
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ddra.bench.real.mined import node_image, record, repo_screen, versions, yield_screens
from ddra.bench.real.mined.commit_hits import pr_ref
from ddra.bench.real.mined.files import split_fix
from ddra.bench.real.mined.gh import Gh, GhError, NotFoundError
from ddra.bench.real.mined.pr import PullRequest, parse
from ddra.bench.real.mined.queries import (
    BOTS,
    MERGED_SINCE,
    PACKAGES,
    PAGE_SIZE,
    PR_SEARCH,
    checks_query,
    pr_search,
    pulls_query,
    search_path,
)
from ddra.bench.real.mined.record import Candidate
from ddra.bench.real.mined.screen import Anchor, anchor, first_pass

MAX_PER_REPO = 2
MAX_WORKFLOWS = 6
PULLS_PER_QUERY = 20


@dataclass
class Stats:
    seen: int = 0
    screened: int = 0  # passed the search screen and got the per-PR REST screen
    picked: int = 0
    reasons: Counter[str] = field(default_factory=Counter)


def _text(gh: Gh, repo: str, path: str, ref: str) -> str | None:
    """A file's text at `ref` through the contents API, None if it is not there."""
    try:
        data = gh.rest(f"repos/{repo}/contents/{path}?ref={ref}")
    except NotFoundError:
        return None
    if not isinstance(data, dict) or data.get("encoding") != "base64":
        return None
    return base64.b64decode(str(data.get("content", ""))).decode("utf-8", errors="replace")


def _ci_major(gh: Gh, repo: str, ref: str) -> int | None:
    try:
        listing = gh.rest(f"repos/{repo}/contents/.github/workflows?ref={ref}")
    except NotFoundError:
        return None
    names = sorted(str(f.get("name", "")) for f in listing if isinstance(f, dict)) if isinstance(listing, list) else []
    majors = []
    for name in [n for n in names if n.endswith((".yml", ".yaml"))][:MAX_WORKFLOWS]:
        text = _text(gh, repo, f".github/workflows/{name}", ref)
        if text and (m := node_image.from_ci(text)) is not None:
            majors.append(m)
    return max(majors) if majors else None


def _skip(pr: PullRequest, stage: str, reason: str, **extra: Any) -> Candidate:
    return Candidate(key=pr.key, status="skipped", reason=reason, stage=stage, repo=pr.repo, pr=pr.number,  # type: ignore[arg-type]
                     url=pr.url, title=pr.title[:200], bot=pr.author, merged_at=pr.merged_at, license=pr.license,
                     stars=pr.stars, **extra)  # fmt: skip


def _yield_skip(pr: PullRequest, reason: str, facts: dict[str, Any]) -> Candidate:
    """A skip by one of the yield screens: the reason starts with its code, also stored as reason_code."""
    return _skip(pr, "repo", reason, reason_code=reason.split(":", 1)[0], **facts)


def _check_runs(gh: Gh, repo: str, sha: str) -> Any:
    """The bump commit's check runs (one extra read), None when GitHub does not have them."""
    try:
        return gh.rest(f"repos/{repo}/commits/{sha}/check-runs?per_page=100")
    except NotFoundError:
        return None


def screen(gh: Gh, pr: PullRequest, picks_in_repo: int) -> Candidate:
    """The full screen of one PR (search data first, then REST)."""
    if reason := first_pass(pr):
        return _skip(pr, "search", reason)
    anc = anchor(pr)
    assert isinstance(anc, Anchor)  # first_pass passed
    shas = {"bump_sha": anc.bump.sha, "fix_sha": anc.fix.sha, "parent_sha": anc.parent}
    if picks_in_repo >= MAX_PER_REPO:
        return _skip(pr, "repo", f"repo already has {MAX_PER_REPO} picks", **shas)
    bump_files = gh.rest(f"repos/{pr.repo}/compare/{shas['parent_sha']}...{shas['bump_sha']}").get("files") or []
    shape = repo_screen.bump_shape(bump_files)
    if isinstance(shape, str):
        return _skip(pr, "repo", shape, **shas)
    found = versions.parse(pr.title, shape.manifest_patch)
    if found is None:
        return _skip(pr, "repo", "title names no single package", **shas)
    facts: dict[str, Any] = shas | {
        "package": found.package,
        "old_version": found.old_version,
        "new_version": found.new_version,
        "lockfile": shape.lockfile,
        "project_dir": shape.project_dir,
    }
    fix_files = gh.rest(f"repos/{pr.repo}/compare/{shas['bump_sha']}...{shas['fix_sha']}").get("files") or []
    fix = split_fix(repo_screen.changed(fix_files), shape.project_dir)
    facts |= {"fix_source": list(fix.source), "fix_tests": list(fix.tests)}
    if fix.problems:
        return _skip(pr, "repo", "; ".join(fix.problems)[:300], **facts)
    if reason := yield_screens.fix_whitespace_only(fix_files):
        return _yield_skip(pr, reason, facts)
    prefix = f"{shape.project_dir}/" if shape.project_dir else ""
    package_json = _text(gh, pr.repo, f"{prefix}package.json", shas["bump_sha"]) or ""
    problem, test = repo_screen.package_problems(package_json)
    facts["test_script"] = test[:300]
    if problem:
        return _skip(pr, "repo", problem, **facts)
    if reason := yield_screens.typecheck_only_script(package_json):
        return _yield_skip(pr, reason, facts)
    nvmrc = _text(gh, pr.repo, f"{prefix}.nvmrc", shas["bump_sha"]) or _text(gh, pr.repo, ".nvmrc", shas["bump_sha"])
    nvmrc = nvmrc or _text(gh, pr.repo, ".node-version", shas["bump_sha"])
    ci = None if nvmrc else _ci_major(gh, pr.repo, shas["bump_sha"])
    major, why = node_image.choose(nvmrc, ci, repo_screen.engines_node(package_json))
    image = node_image.image_for(major)
    facts["node"] = why
    if image is None:
        return _skip(pr, "repo", f"node {major}: no pinned image", **facts)
    facts["image"] = image
    if reason := yield_screens.bump_failure_not_test(_check_runs(gh, pr.repo, shas["bump_sha"])):
        return _yield_skip(pr, reason, facts)
    checks = anc.bump.checks or "none recorded"
    return Candidate(key=pr.key, status="picked", reason=f"bump checks {checks}; human source fix passed", stage="repo",
                     repo=pr.repo, pr=pr.number, url=pr.url, title=pr.title[:200], bot=pr.author,
                     merged_at=pr.merged_at, license=pr.license, stars=pr.stars, **facts)  # fmt: skip


def search_refs(gh: Gh, bot: str, pkg: str, max_pages: int, since: str = MERGED_SINCE) -> Iterator[tuple[str, int]]:
    """PR references from commit search, in GitHub's order, without repeats."""
    seen: set[tuple[str, int]] = set()
    for page in range(1, max_pages + 1):
        items = gh.rest(search_path(bot, pkg, page, since)).get("items") or []
        for item in items:
            if (ref := pr_ref(item)) is not None and ref not in seen:
                seen.add(ref)
                yield ref
        if len(items) < PAGE_SIZE:
            return


def pr_search_nodes(gh: Gh, bot: str, pkg: str, max_pages: int, since: str = MERGED_SINCE) -> list[dict[str, Any]]:
    """PR nodes straight from GraphQL pull-request search (50 a page)."""
    out: list[dict[str, Any]] = []
    after: str | None = None
    for _ in range(max_pages):
        page = gh.graphql(PR_SEARCH, {"q": pr_search(bot, pkg, since), "after": after})
        found = (page.get("data") or {}).get("search") or {}
        out += [n for n in found.get("nodes") or [] if n]
        info = found.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            break
        after = info.get("endCursor")
    return out


def pull_nodes(gh: Gh, refs: list[tuple[str, int]]) -> list[dict[str, Any]]:
    """The GraphQL PR node for each ref (missing ones are left out)."""
    out: list[dict[str, Any]] = []
    for start in range(0, len(refs), PULLS_PER_QUERY):
        batch = refs[start : start + PULLS_PER_QUERY]
        data = gh.graphql(pulls_query(batch), {}).get("data") or {}
        out += [pr for i in range(len(batch)) if (pr := ((data.get(f"p{i}") or {}).get("pullRequest")))]
    return out


def _npm_shape(pr: PullRequest) -> str:
    return first_pass(pr, checks=False)


def with_checks(gh: Gh, prs: list[PullRequest], shape: Callable[[PullRequest], str] = _npm_shape) -> list[PullRequest]:
    """`prs` with the check state of each PR's last bot commit and final commit filled in, for the PRs `shape` finds
    no problem with (the others are returned as they are)."""
    wanted: list[tuple[str, str]] = []
    for pr in prs:
        if not shape(pr):
            found = anchor(pr)
            assert isinstance(found, Anchor)
            wanted += [(pr.repo, found.bump.sha), (pr.repo, found.fix.sha)]
    states: dict[tuple[str, str], str] = {}
    for start in range(0, len(wanted), PULLS_PER_QUERY):
        batch = wanted[start : start + PULLS_PER_QUERY]
        data = gh.graphql(checks_query(batch), {}).get("data") or {}
        for i, ref in enumerate(batch):
            obj = (data.get(f"c{i}") or {}).get("object") or {}
            states[ref] = str((obj.get("statusCheckRollup") or {}).get("state") or "")
    return [
        dataclasses.replace(pr, commits=tuple(
            dataclasses.replace(c, checks=states.get((pr.repo, c.sha), c.checks)) for c in pr.commits))
        for pr in prs
    ]  # fmt: skip


def mine(gh: Gh, out: Path, *, packages: tuple[str, ...] = PACKAGES, bots: tuple[str, ...] = tuple(BOTS),
         max_pages: int = 3, max_picks: int | None = None, log: Callable[[str], None] = print,
         source: str = "commits", since: str = MERGED_SINCE) -> Stats:  # fmt: skip
    existing = record.load(out)
    seen = {c.key for c in existing}
    per_repo = Counter(c.repo for c in existing if c.status == "picked")
    stats = Stats(picked=sum(per_repo.values()))
    for pkg in packages:
        for bot in bots:
            try:
                if source == "prs":
                    nodes = pr_search_nodes(gh, bot, pkg, max_pages, since)
                else:
                    refs = [r for r in search_refs(gh, bot, pkg, max_pages, since) if f"{r[0]}#{r[1]}" not in seen]
                    nodes = pull_nodes(gh, refs)
                parsed = [pr for node in nodes if (pr := parse(node)) is not None]
                prs = with_checks(gh, [pr for pr in parsed if pr.key not in seen])
            except GhError as exc:  # not cached, so a rerun tries this query again
                log(f"SKIP query {bot} {pkg}: {exc}"[:300])
                continue
            for pr in prs:
                if pr.key in seen:
                    continue
                seen.add(pr.key)
                stats.seen += 1
                try:
                    cand = screen(gh, pr, per_repo[pr.repo])
                except (GhError, KeyError, IndexError, ValueError, AttributeError) as exc:
                    cand = _skip(pr, "repo", f"screen error: {type(exc).__name__}: {exc}"[:300])
                stats.screened += cand.stage == "repo"
                stats.reasons[cand.reason.split(":")[0][:60]] += 1
                if cand.status == "picked":
                    per_repo[pr.repo] += 1
                    stats.picked += 1
                    log(f"PICK {pr.url} {cand.package} {cand.old_version} -> {cand.new_version} {cand.lockfile}")
                record.append(out, cand)
                if max_picks is not None and stats.picked >= max_picks:
                    return stats
    return stats
