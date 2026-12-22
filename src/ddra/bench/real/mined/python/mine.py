"""Run the Python search: each planned window -> shape -> files and title -> check states (batched) -> the screens
per PR -> the fetched trees. One Candidate per PR goes to candidates.jsonl. A rerun skips PRs already there and
does not ask GitHub again for a cached answer.
"""

import dataclasses
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path

from ddra.bench.real.mined import record
from ddra.bench.real.mined.gh import Gh, GhError
from ddra.bench.real.mined.mine import MAX_PER_REPO, PULLS_PER_QUERY, _skip, with_checks
from ddra.bench.real.mined.pr import PullRequest, parse
from ddra.bench.real.mined.python import queries, tree
from ddra.bench.real.mined.python.budget import BudgetSpentError
from ddra.bench.real.mined.python.files import UNSUPPORTED
from ddra.bench.real.mined.python.screen import Hit, files_problem, screen, shape_problem
from ddra.bench.real.mined.queries import PR_SEARCH
from ddra.bench.real.mined.record import Candidate


def pages(gh: Gh, query: str) -> Iterator[list[PullRequest]]:
    after: str | None = None
    for _ in range(queries.MAX_PAGES):
        found = (gh.graphql(PR_SEARCH, {"q": query, "after": after}).get("data") or {}).get("search") or {}
        yield [pr for node in found.get("nodes") or [] if node and (pr := parse(node)) is not None]
        info = found.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            return
        after = info.get("endCursor")


def with_files(gh: Gh, prs: list[PullRequest]) -> list[Hit]:
    out = []
    for start in range(0, len(prs), PULLS_PER_QUERY):
        batch = prs[start : start + PULLS_PER_QUERY]
        data = gh.graphql(queries.files_query([(pr.repo, pr.number) for pr in batch]), {}).get("data") or {}
        for i, pr in enumerate(batch):
            found = ((data.get(f"f{i}") or {}).get("pullRequest") or {}).get("files") or {}
            paths = tuple(str(n.get("path", "")) for n in found.get("nodes") or [] if n)
            out.append(Hit(pr, paths, int(found.get("totalCount") or 0)))
    return out


def _screened(gh: Gh, h: Hit, picks_in_repo: int, trees: Path) -> Candidate:
    if picks_in_repo >= MAX_PER_REPO:
        return _skip(h.pr, "repo", f"repo already has {MAX_PER_REPO} picks", reason_code="repo_cap")
    try:
        found = screen(gh, h)
    except (GhError, KeyError, IndexError, ValueError, AttributeError) as exc:
        return _skip(h.pr, "repo", f"screen error: {type(exc).__name__}: {exc}"[:300], reason_code="screen_error")
    if found.status == "picked" or found.reason_code in {f"only_{k}" for k in UNSUPPORTED}:
        return tree.screen(found, trees)
    return found


def _page(gh: Gh, prs: list[PullRequest], per_repo: Counter[str], trees: Path) -> Iterator[Candidate]:
    """Every PR of one search page, decided: the cheap screens on all of them, then the costly ones one by one."""
    shaped = []
    for pr in prs:
        code, reason = shape_problem(pr)
        if code:
            yield _skip(pr, "search", reason, reason_code=code)
        else:
            shaped.append(pr)
    kept = []
    for h in with_files(gh, shaped):
        code, reason = files_problem(h)
        if code:
            yield _skip(h.pr, "search", reason, reason_code=code)
        else:
            kept.append(h)
    states = {pr.key: pr for pr in with_checks(gh, [h.pr for h in kept], shape=lambda _: "")}
    for h in kept:
        yield _screened(gh, dataclasses.replace(h, pr=states[h.pr.key]), per_repo[h.pr.repo], trees)


def mine(gh: Gh, out: Path, trees: Path, *, round_no: int, log: Callable[[str], None] = print) -> str:
    """Mine one round. Returns why it stopped: `done` or the budget message. A window GitHub does not answer is
    logged and left; nothing of it is cached, so a rerun asks again."""
    existing = record.load(out)
    seen = {c.key for c in existing}
    per_repo = Counter(c.repo for c in existing if c.status == "picked")
    for family, query in queries.searches(round_no):
        window = f"{family} {query.split('merged:')[1][:22]}"
        try:
            for prs in pages(gh, query):
                fresh = {pr.key: pr for pr in prs if pr.key not in seen}
                for c in _page(gh, list(fresh.values()), per_repo, trees):
                    record.append(out, c)
                    seen.add(c.key)
                    if c.status == "picked":
                        per_repo[c.repo] += 1
                        log(f"PICK {c.url} {c.package} {c.old_version} -> {c.new_version} {c.lockfile} {c.label}")
        except BudgetSpentError as exc:
            return str(exc)
        except GhError as exc:
            log(f"INCOMPLETE {window}: {exc}"[:300])
        log(f"{window}: {len(seen)} PRs seen, {sum(per_repo.values())} picked, {gh.calls} requests in this run")
    return "done"
