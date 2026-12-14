"""The run's outcome, put on top of the proposal comment when the run ends. The original proposal (diff and hash)
stays below it unchanged, and the comment stops asking for approval.

Only our own fixed text goes in: the end state, its reason code (filtered to code characters), and our commit sha.
No model text, no repo content, no secrets.
"""

import re

_CODE = re.compile(r"[^A-Za-z0-9_.:-]")
_SHA = re.compile(r"[0-9a-f]{7,64}")

_WHAT_NEXT = {
    "APPROVED_AWAITING_HUMAN_MERGE": "The fix is pushed, CI is green and the PR is approved. Merging is up to a human.",
    "NEEDS_HUMAN": "ddra stopped here and handed this PR to a human.",
    "CANCELLED": "The PR was closed or changed, so ddra stopped.",
    "SUPERSEDED": "The PR's head moved on; a newer run handles the new head.",
    "FAILED": "ddra hit an error and stopped. Nothing was pushed by this run.",
}


def marker(run_id: str) -> str:
    return f"<!-- ddra:outcome run={_CODE.sub('_', run_id)} -->"


def render(run_id: str, state: str, reason: str, commit: str | None = None) -> str:
    state = _CODE.sub("_", state)
    lines = [
        marker(run_id),
        f"### ddra: run ended ({state})",
        "",
        f"Reason: `{_CODE.sub('_', reason) or 'none'}`",
        "",
        _WHAT_NEXT.get(state, "ddra stopped."),
    ]
    if commit and _SHA.fullmatch(commit):
        lines += ["", f"Commit pushed by this run: {commit}"]
    lines += ["", "This proposal is closed: `/ddra approve` and `/ddra reject` replies are no longer read."]
    return "\n".join(lines) + "\n"
