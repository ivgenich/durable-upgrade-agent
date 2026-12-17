"""The run's outcome, put on top of the proposal comment when the run ends. The original proposal (diff and hash)
stays below it unchanged, and the comment stops asking for approval.

Only our own fixed text goes in: the end state, its reason code (filtered to code characters), a fixed next step
for that reason (next_steps.py), and our commit sha. No model text, no repo content, no secrets.
"""

import re

from ddra.approval.next_steps import next_step

CODE = re.compile(r"[^A-Za-z0-9_.:-]")
_RUN_ID = re.compile(r"[^A-Za-z0-9_.:/-]")  # a run id is ddra:v1:<owner>/<repo>:<pr>:<sha>: it keeps its slash
_SHA = re.compile(r"[0-9a-f]{7,64}")

WHAT_NEXT = {
    "APPROVED_AWAITING_HUMAN_MERGE": "The fix is pushed, CI is green and the PR is approved. Merging is up to a human.",
    "NEEDS_HUMAN": "ddra stopped here and handed this PR to a human.",
    "CANCELLED": "The PR was closed or changed, so ddra stopped.",
    "SUPERSEDED": "The PR's head moved on; a newer run handles the new head.",
    "FAILED": "ddra hit an error and stopped. Nothing was pushed by this run.",
}


# What happened, for a reason the state's line above would get wrong. Only the drainer ends a run with these.
WHAT_HAPPENED = {
    "workflow_version_retired": (
        "ddra was upgraded while this run was in flight, and the new version cannot continue it. Nothing was "
        "pushed by this run."
    ),
    "workflow_cancelled": (
        "ddra's workflow for this run was cancelled, so the run stopped. Nothing was pushed by this run."
    ),
    "workflow_max_recovery_attempts_exceeded": (
        "ddra restarted this run too many times, so it stopped it. Nothing was pushed by this run."
    ),
}


def what_next(state: str, reason: str) -> str:
    return WHAT_HAPPENED.get(reason) or WHAT_NEXT.get(state, "ddra stopped.")


def marker(run_id: str) -> str:
    """The exact run id, as the proposal marker writes it. No `>` can pass the filter, so the id cannot end the
    HTML comment early."""
    return f"<!-- ddra:outcome run={_RUN_ID.sub('_', run_id)} -->"


def markers(run_id: str) -> tuple[str, ...]:
    """The current marker and the one ddra-5 wrote (its `/` replaced by `_`): an outcome edit made before an
    upgrade is still recognised, so it is never written a second time."""
    legacy = f"<!-- ddra:outcome run={CODE.sub('_', run_id)} -->"
    return (marker(run_id), legacy) if legacy != marker(run_id) else (marker(run_id),)


def render(run_id: str, state: str, reason: str, commit: str | None = None) -> str:
    state = CODE.sub("_", state)
    lines = [
        marker(run_id),
        f"### ddra: run ended ({state})",
        "",
        f"Reason: `{CODE.sub('_', reason) or 'none'}`",
        "",
        f"Next step: {next_step(reason)}",
        "",
        what_next(state, reason),
    ]
    if commit and _SHA.fullmatch(commit):
        lines += ["", f"Commit pushed by this run: {commit}"]
    lines += ["", "This proposal is closed: `/ddra approve` and `/ddra reject` replies are no longer read."]
    return "\n".join(lines) + "\n"
