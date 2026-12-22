"""Reading the PR and its trees: load, checkout (rebuilt on replay), and the lockfile/scripts preflight."""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dbos import DBOS

from ddra.ecosystems import dispatch
from ddra.ecosystems.npm import runner_record
from ddra.ecosystems.python.layout import Layout
from ddra.github import observe
from ddra.github.checkout import checkout
from ddra.github.event_router import refusal_code
from ddra.github.retry import transient_retry
from ddra.security import lockfiles, npmrc_check, python_checks, scripts_check
from ddra.security.reasons import Finding
from ddra.storage import runs
from ddra.workflows import durable_retry, runtime
from ddra.workflows.db_retry import with_db
from ddra.workflows.step_trace import annotate, traced


@DBOS.step()
@traced
@transient_retry
def load_pr_step(run_id: str) -> dict[str, Any]:
    """The run's PR as GitHub shows it now. `refused`: why ddra never works on it (a fork's branch, or an author that
    is not an update bot; github/event_router.refusal, the rule ddra-serve and ddra-live apply before a run exists),
    or None. Checked here too, so a run that was created anyway (by hand, or by an older router) stops before it
    downloads anything."""
    run = with_db(runtime.current().database_url, lambda conn: runs.get(conn, run_id))  # a read: safe to repeat
    if run is None:
        raise KeyError(run_id)
    pull = runtime.current().github(run.repo).get(f"/repos/{run.repo}/pulls/{run.pr_number}")
    annotate(pr_state=pull.get("state", "open"), head_moved=pull["head"]["sha"] != run.initial_head_sha)
    return {
        "repo": run.repo,
        "pr": run.pr_number,
        "initial_head": run.initial_head_sha,
        "head": pull["head"]["sha"],
        "branch": pull["head"]["ref"],
        "base_sha": pull["base"]["sha"],
        "base_ref": pull["base"]["ref"],
        "title": pull.get("title", ""),
        "state": pull.get("state", "open"),
        "refused": refusal_code(run.repo, pull, runtime.current().update_bots_for(run.repo)),
    }


@DBOS.step()
@traced
@transient_retry
def checkout_step(repo: str, sha: str, dest: str) -> str:
    return _checkout(repo, sha, dest)


def _checkout(repo: str, sha: str, dest: str) -> str:
    gh = runtime.current().github(repo)
    return str(checkout(lambda r, s: gh.get_bytes(f"/repos/{r}/tarball/{s}"), repo, sha, Path(dest)))


def ensure_checkout(repo: str, sha: str, dest: str, *, sleep: Callable[[float], None] = time.sleep) -> str:
    """Not a step: also called on replay, so a wiped work folder is rebuilt (checkout is marker-idempotent).
    A GitHub outage is waited out on the same schedule as a step's (durable_retry), then ends the run as
    `github_unavailable`. The waits are plain sleeps, not DBOS sleeps: this call is not recorded, so its waits must
    not be either (a recorded sleep here would shift the replay's step sequence)."""
    return durable_retry.github(lambda: _checkout_retried(repo, sha, dest), sleep=sleep)


@transient_retry
def _checkout_retried(repo: str, sha: str, dest: str) -> str:
    return _checkout(repo, sha, dest)


def read_or_empty(path: Path) -> bytes:
    return path.read_bytes() if path.is_file() else b""


def preflight_findings(base: Path, head: Path) -> tuple[lockfiles.Preflight, list[Finding]]:
    """Every preflight rule over the two trees; any finding ends the run for a human before anything installs."""
    lock = lockfiles.preflight(base, head)  # npm or yarn v1; anything else is lockfile_unsupported
    findings = [
        *lock.findings,
        *scripts_check.check(read_or_empty(base / "package.json"), read_or_empty(head / "package.json")),
        *npmrc_check.check(base, head),
        *scripts_check.check_workspaces(base, head),
    ]
    return lock, findings


@DBOS.step()
@traced
@transient_retry
def preflight_step(repo: str, base_ref: str, base_dir: str, head_dir: str) -> dict[str, Any]:
    base, head = Path(base_dir), Path(head_dir)
    if (layout := dispatch.classify_dir(base)) is not None:  # uv / pip, or why a Python-looking repo is refused
        py_findings, py_bumps = python_checks.preflight(base, head, layout)
        advisory = observe.workflow_risk(runtime.current().github(repo), repo, base_ref)
        annotate(findings=len(py_findings), bumps=len(py_bumps), advisory=len(advisory))
        builds = python_checks.allowed_sdists(base, head, layout) if isinstance(layout, Layout) else []
        return python_checks.preflight_result(layout, py_findings, py_bumps, advisory, builds)
    lock, findings = preflight_findings(base, head)  # npm or yarn v1
    if lock.kind == "none":
        return {"findings": ["no_npm_lockfile"], "advisory": [], "bumps": []}
    # What the PR upgrades comes from the lockfiles, never from its free-text title.
    advisory = observe.workflow_risk(runtime.current().github(repo), repo, base_ref)
    annotate(findings=len(findings), bumps=len(lock.bumps), advisory=len(advisory), lockfile=lock.kind or "")
    return {
        "findings": [str(f.code) for f in findings],
        "advisory": advisory,
        "bumps": [[b.package, b.from_version, b.to_version] for b in lock.bumps],
        # Recorded once from the base tree, like a Python run's test_cmd (an older output has none: no runner).
        "npm_runner": runner_record.to_record(dispatch.npm_runner(dispatch.dir_reader(base))),
    }
