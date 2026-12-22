"""Screens 1 to 8 of docs/PLAN-python-cases.md: what GitHub's API answers about one PR. Each drop has a stored code.

`shape_problem` needs the search answer only and `files_problem` the PR's file list; `screen` adds two compares and
the bump's check runs. A PR that passes
is `picked` when uv or pip is its lock kind; for Poetry, Pipenv and pdm it is `skipped` with the code `only_<kind>`.
"""

from dataclasses import dataclass
from typing import Any

from ddra.bench.real.mined import mine, repo_screen, yield_screens
from ddra.bench.real.mined.files import split_fix
from ddra.bench.real.mined.gh import Gh
from ddra.bench.real.mined.pr import PullRequest
from ddra.bench.real.mined.python import files, jobs, titles
from ddra.bench.real.mined.python.queries import MAX_FILES
from ddra.bench.real.mined.record import Candidate
from ddra.bench.real.mined.screen import Anchor, anchor, checks_problem, first_pass

LANGUAGES = frozenset({"Python"})


@dataclass(frozen=True, slots=True)
class Hit:
    pr: PullRequest
    paths: tuple[str, ...]
    total_files: int


def _shape_code(reason: str) -> str:
    for start, code in (("licence", "licence"), ("fork", "fork_or_archived"), ("primary", "language")):
        if reason.startswith(start):
            return code
    if reason.endswith(" commits"):
        return "commit_count"
    return "no_human_commit" if reason.startswith("no human") else "commit_shape"


def shape_problem(pr: PullRequest) -> tuple[str, str]:
    """Screen 1, from the search answer alone: (code, reason), or ("", "") when it passes."""
    reason = first_pass(pr, checks=False, languages=LANGUAGES)
    return (_shape_code(reason), reason) if reason else ("", "")


def files_problem(h: Hit) -> tuple[str, str]:
    """Screens 2 and 3: the changed files of the whole PR, and its title."""
    if h.total_files > MAX_FILES or len(h.paths) != h.total_files:
        return "too_many_files", f"{h.total_files} files"
    if not any(files.lock_kind(p) for p in h.paths):
        return "no_lock_changed", "no Python lock or pin file changed"
    if not any(files.is_source(p) for p in h.paths):
        return "no_source_changed", "no writable .py source file changed"
    if titles.parse(h.pr.title) is None:
        return "title", "title names no single package"
    return "", ""


def bump_kind(names: list[str]) -> tuple[str, str]:
    """(lock kind, problem) of the bump's own diff."""
    if extra := [n for n in names if not files.is_manifest(n.rsplit("/", 1)[-1])]:
        return "", f"bump changes more than manifests and locks: {extra[:3]}"
    kinds = {files.lock_kind(n) for n in names if "/" not in n} - {""}
    if not kinds:
        return "", f"bump changes no lock or pin file at the root: {names[:3]}"
    return next(k for k in (*files.UNSUPPORTED, "uv", "pip") if k in kinds), ""


def screen(gh: Gh, h: Hit) -> Candidate:
    """Screens 4 to 8 for a hit that passed screens 1 to 3 and whose check states are filled in."""
    pr = h.pr
    anc, bump = anchor(pr), titles.parse(pr.title)
    if not isinstance(anc, Anchor) or bump is None:
        raise ValueError(f"{pr.key}: did not pass screens 1 to 3")
    facts: dict[str, Any] = {
        "bump_sha": anc.bump.sha, "fix_sha": anc.fix.sha, "parent_sha": anc.parent,
        "package": bump.package, "old_version": bump.old_version, "new_version": bump.new_version,
    }  # fmt: skip

    def drop(code: str, reason: str) -> Candidate:
        return mine._skip(pr, "repo", reason[:300], reason_code=code, **facts)

    if reason := checks_problem(anc):
        return drop("checks", reason)
    bump_files = gh.rest(f"repos/{pr.repo}/compare/{anc.parent}...{anc.bump.sha}").get("files") or []
    kind, problem = bump_kind([c.path for c in repo_screen.changed(bump_files)])
    if problem:
        return drop("lock_not_at_root" if "at the root" in problem else "bump_changes_more", problem)
    facts["lockfile"] = kind
    fix_files = gh.rest(f"repos/{pr.repo}/compare/{anc.bump.sha}...{anc.fix.sha}").get("files") or []
    changed = repo_screen.changed(fix_files)
    fix = split_fix(changed, "", files.RULES)
    facts |= {"fix_source": list(fix.source), "fix_tests": list(fix.tests)}
    if fix.problems:
        return drop(files.fix_code(changed, fix.problems), "; ".join(fix.problems))
    if reason := yield_screens.fix_whitespace_only(fix_files):
        return drop(yield_screens.FIX_WHITESPACE_ONLY, reason)
    runs = mine._check_runs(gh, pr.repo, anc.bump.sha)
    if reason := yield_screens.bump_failure_not_test(runs, jobs.is_test_job):
        return drop(yield_screens.BUMP_FAILURE_NOT_TEST, reason)
    if kind in files.UNSUPPORTED:
        return drop(f"only_{kind}", f"{kind} lock; every screen on GitHub's API passed")
    return Candidate(key=pr.key, status="picked", reason=f"bump checks {anc.bump.checks or 'none recorded'}",
                     stage="repo", repo=pr.repo, pr=pr.number, url=pr.url, title=pr.title[:200], bot=pr.author,
                     merged_at=pr.merged_at, license=pr.license, stars=pr.stars, **facts)  # fmt: skip
