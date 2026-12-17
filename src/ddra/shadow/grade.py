"""`grade`: label every repaired shadow case that has no grade yet, weeks after its repair, against the human's fix.

  correct         the human fix changed tests on the frozen head, the case passes the mined-case gradeable rule, and
                  our stored patch + those hidden tests pass in the sandbox
  incorrect       the same, but our patch + hidden tests fail, fail on a repeat (flaky), or the repair stored no
                  patch at all (a failed repair stays in the denominator)
  not_gradeable   with a reason: no human fix on the frozen head (closed, superseded, merged as is, ...),
                  no test change in the fix, the fix out of scope, the case not valid in the sandbox, ...
  pending         the PR is still open, or GitHub could not be read: nothing is written, the next run tries again

A case whose sandbox install failed (ledger.install_failed), or whose lockfile needs a host the sandbox proxy blocks
(ledger.host_blocked), is not graded at all: the model never saw it.

A grade line is appended once per case and never rewritten; a graded case is never graded again, and the repair is
never re-run (the grade uses the patch bytes the repair stored). No model is called; GitHub is read, never written.
"""

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

from ddra.bench.real import validate as real_validate
from ddra.bench.real.build import OutOfScopeError
from ddra.bench.real.case import RealCase
from ddra.bench.real.git_fetch import GitError
from ddra.bench.real.mined.gh import Gh, GhError
from ddra.bench.real.validate import Validation
from ddra.core.paths import work_dir
from ddra.shadow import fate as pr_fate
from ddra.shadow import ledger as shadow_ledger
from ddra.shadow import sandbox_grade
from ddra.shadow.sandbox_grade import NotGradeableError

Outcome = Literal["correct", "incorrect", "not_gradeable", "pending"]
GRADES = Path("results/shadow/grades")
REPEATS = 2  # as the hold-out 2 rule validates a mined case (`--repeat 2`)


@dataclass
class Label:
    outcome: Outcome
    reason: str
    human_fix_ref: str | None = None
    hidden_tests: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)


class Sandbox(Protocol):
    def build(self, case: dict[str, Any], fix_sha: str) -> RealCase: ...

    def validate(self, case: RealCase, repeats: int) -> Validation: ...


@dataclass
class DockerSandbox:
    """The real thing: the mined-case builder (git only) and bench.real.validate (Docker, offline tests)."""

    root: Path

    def build(self, case: dict[str, Any], fix_sha: str) -> RealCase:
        return sandbox_grade.build(case, fix_sha, self.root / "cases")

    def validate(self, case: RealCase, repeats: int) -> Validation:
        return real_validate.validate(case, work=self.root / "work", repeats=repeats)


def _sandbox_grade(
    case: dict[str, Any], repair: dict[str, Any], fix: pr_fate.Fate, sandbox: Sandbox, repo_root: Path, repeats: int
) -> Label:
    ref = fix.ref or None
    try:
        built = sandbox.build(case, fix.fix_sha)
    except (OutOfScopeError, GitError) as exc:
        return Label("not_gradeable", f"human fix out of scope or not fetchable: {exc}"[:300], ref)
    hidden = list(built.hidden_files)
    if not hidden:
        return Label("not_gradeable", "human fix changed no test file: no hidden tests", ref)
    human = sandbox.validate(built, repeats)
    evidence: dict[str, Any] = {"human": sandbox_grade.evidence(human)}
    if not human.ok:
        return Label(
            "not_gradeable", f"case not valid in the sandbox: {'; '.join(human.problems)}"[:300], ref, hidden, evidence
        )
    if not repair.get("patch_path"):
        # A gradeable case the repair left without a patch (NEEDS_HUMAN, budget, error, a patch too big to keep) is a
        # failed repair: it stays in the denominator as incorrect, so failures cannot drop out of the rate.
        why = f"no patch stored (end state {repair.get('end_state')})"
        return Label("incorrect", why[:300], ref, hidden, evidence | {"patch": None})
    patch_path = sandbox_grade.patch_file(repo_root, str(repair["patch_path"]))
    patch = sandbox_grade.load_patch(patch_path, repair.get("patch_sha256"), built.repo_dir)
    ours = sandbox.validate(sandbox_grade.with_patch(built, patch), repeats)
    evidence["patch"] = sandbox_grade.evidence(ours, ours=True)
    passed = sandbox_grade.step_passed(ours)
    if passed is None:
        why = "; ".join(evidence["patch"]["problems"]) or "the patch check did not run"
        return Label("not_gradeable", f"patch grading did not finish: {why}"[:300], ref, hidden, evidence)
    if passed:
        return Label("correct", "our patch + hidden tests pass", ref, hidden, evidence)
    if any(p.startswith("flaky: fixed") for p in ours.problems):
        return Label("incorrect", "our patch + hidden tests passed once and failed on a repeat", ref, hidden, evidence)
    rc = ours.fixed.exit_code if ours.fixed else None
    return Label("incorrect", f"our patch + hidden tests fail (rc {rc})", ref, hidden, evidence)


def grade_case(
    case: dict[str, Any],
    repair: dict[str, Any],
    *,
    gh: pr_fate.Reader,
    sandbox: Sandbox,
    repo_root: Path,
    repeats: int = REPEATS,
) -> Label:
    """The label for one repaired case. Never raises: an unexpected error leaves the case pending."""
    if case.get("ecosystem") == "python":
        return Label("not_gradeable", "Python cases: the mined-case builder covers npm and yarn v1 only")
    try:
        fix = pr_fate.lookup(gh, str(case["repo"]), int(case["pr"]), str(case["head_sha"]), str(case["package"]))
    except GhError as exc:
        return Label("pending", f"GitHub could not be read: {exc}"[:300])
    if fix.state == "open":
        return Label("pending", fix.reason)
    if fix.state == "not_fixed":
        return Label("not_gradeable", fix.reason, fix.ref or None)
    try:
        return _sandbox_grade(case, repair, fix, sandbox, repo_root, repeats)
    except NotGradeableError as exc:
        return Label("not_gradeable", str(exc), fix.ref or None)
    except Exception as exc:  # a grader or sandbox failure must not label the patch; the next run tries again
        return Label("pending", f"grader error: {type(exc).__name__}: {exc}"[:300], fix.ref or None)


def ungraded(records: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """(case, repair) for every repaired case with no grade, in ledger order. A case whose sandbox install failed, or
    whose lockfile needs a blocked host, is never graded: the model never saw it, so it stays out of every rate."""
    cases = shadow_ledger.by_kind(records, "case")
    repairs = shadow_ledger.by_kind(records, "repair")
    graded = shadow_ledger.by_kind(records, "grade")
    out = [(cases[cid], repairs[cid]) for cid in cases if cid in repairs and cid not in graded]
    return [(c, r) for c, r in out if not shadow_ledger.never_ran(str(r.get("end_state") or ""))]


def record_for(case_id: str, label: Label, evidence_path: str, now: datetime) -> dict[str, Any]:
    return {
        "kind": "grade",
        "case_id": case_id,
        "graded_at": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "outcome": label.outcome,
        "reason": label.reason,
        "human_fix_ref": label.human_fix_ref,
        "hidden_tests": len(label.hidden_tests),
        "evidence_path": evidence_path,
    }


def run(
    *,
    ledger: Path,
    repo_root: Path,
    gh: pr_fate.Reader,
    sandbox: Sandbox,
    repeats: int = REPEATS,
    limit: int | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> list[tuple[str, Label]]:
    """Grade every repaired, ungraded case (at most `limit`). Appends a grade line for each label but pending."""
    out: list[tuple[str, Label]] = []
    for case, repair in ungraded(shadow_ledger.read_dicts(ledger))[:limit]:
        cid = str(case["case_id"])
        label = grade_case(case, repair, gh=gh, sandbox=sandbox, repo_root=repo_root, repeats=repeats)
        out.append((cid, label))
        if label.outcome == "pending":
            continue
        graded_at = now()
        rel = GRADES / f"{sandbox_grade.task_id(cid)}.json"
        doc = {
            "case_id": cid,
            "graded_at": graded_at.isoformat(timespec="seconds"),
            "outcome": label.outcome,
            "reason": label.reason,
            "human_fix_ref": label.human_fix_ref,
            "hidden_tests": label.hidden_tests,
            "repair": {k: repair.get(k) for k in ("ran_at", "model", "patch_path", "patch_sha256", "end_state")},
            **label.evidence,
        }
        (repo_root / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo_root / rel).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        shadow_ledger.append_grade(ledger, record_for(cid, label, rel.as_posix(), graded_at))
    return out


def look_up(*, ledger: Path, gh: pr_fate.Reader) -> int:
    """Read every ungraded case's PR fate from GitHub, writing nothing but the client's cache. How many were read.

    The nightly workflow runs this step with a token, then the grade step offline over the same cache with no token,
    so no GitHub token is in the environment while repository tests run in the sandbox."""
    n = 0
    for case, _repair in ungraded(shadow_ledger.read_dicts(ledger)):
        if case.get("ecosystem") == "python":
            continue
        try:
            pr_fate.lookup(gh, str(case["repo"]), int(case["pr"]), str(case["head_sha"]), str(case["package"]))
        except GhError as exc:
            print(f"{case['case_id']}: GitHub could not be read: {exc}"[:300], file=sys.stderr)
            continue
        n += 1
    return n


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="shadow grade", description=__doc__.split("\n", 1)[0] if __doc__ else None)
    p.add_argument("--root", type=Path, default=Path(), help="repository root (holds results/shadow/)")
    p.add_argument("--repeat", type=int, default=REPEATS, help="sandbox repeats per check (default 2)")
    p.add_argument("--limit", type=int, default=None, help="grade at most this many cases")
    p.add_argument("--http-cache", type=Path, help="GitHub answer cache (default: a fresh folder per run)")
    p.add_argument("--lookup-only", action="store_true", help="only read the PRs' fates into the cache; grade nothing")
    p.add_argument("--offline", action="store_true", help="read GitHub only from --http-cache (no token needed)")
    args = p.parse_args(argv)
    if args.offline and args.http_cache is None:
        p.error("--offline needs --http-cache")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    # A fresh cache per run by default: a PR's state changes over time.
    gh = Gh(cache=args.http_cache or work_dir("shadow", "http", stamp), offline=args.offline)
    ledger = args.root / shadow_ledger.LEDGER
    if args.lookup_only:
        print(f"read the fate of {look_up(ledger=ledger, gh=gh)} case(s); {gh.calls} GitHub requests")
        return 0
    labels = run(
        ledger=ledger,
        repo_root=args.root,
        gh=gh,
        sandbox=DockerSandbox(work_dir("shadow")),
        repeats=args.repeat,
        limit=args.limit,
    )
    for cid, label in labels:
        print(f"{cid}: {label.outcome}: {label.reason}")
    print(
        f"{len(labels)} case(s) looked at, {sum(lb.outcome != 'pending' for _, lb in labels)} graded", file=sys.stderr
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
