"""The hand-over comment: posted once when a run ends NEEDS_HUMAN or FAILED before any proposal was posted, so the
PR is never left with no word from ddra (the first live Python run ended NEEDS_HUMAN and said nothing).

It is not a proposal: no hash, no `/ddra approve` line, and nothing in it is ever pushed. Our own fixed text, plus
the diff of the patch the run made (when it made one) inside a fence, folded away under a "not pushed" label. The
reason is our own code filtered to code characters; the model's summary is not shown.
"""

import re

from ddra.approval import outcome
from ddra.approval.next_steps import next_step
from ddra.approval.proposal import fenced_block
from ddra.core.diff import MAX_CHARS, cap, visible

_RUN_ID = re.compile(r"[^A-Za-z0-9_.:/-]")  # like the outcome marker: the id keeps its slash, never a `>`

NOT_PUSHED = "The patch ddra made (not pushed: ddra will not push this; review it yourself)"
NO_DIFF = "The patch ddra made could not be shown (its work folder was gone)."


def marker(run_id: str, instance: str = "") -> str:
    """With `instance` (the run row's id, as the proposal marker has it) a hand-over an earlier run posted under the
    same run id is not taken for this run's: this run then posts its own (handover_steps)."""
    tail = f" instance={_RUN_ID.sub('_', instance)}" if instance else ""
    return f"<!-- ddra:handover run={_RUN_ID.sub('_', run_id)}{tail} -->"


def render(
    run_id: str, state: str, reason: str, diff_text: str | None = None, notice: str = "", instance: str = ""
) -> str:
    """`diff_text`: None when the run made no patch, "" when it made one that could not be diffed any more.
    `notice`: one plain sentence of ours (verification.outcomes), never the model's or the repo's."""
    state = outcome.CODE.sub("_", state)
    lines = [
        marker(run_id, instance),
        f"### ddra: handed over to a human ({state})",
        "",
        f"Reason: `{outcome.CODE.sub('_', reason) or 'none'}`",
        "",
        f"Next step: {next_step(reason)}",
        "",
        outcome.WHAT_NEXT.get(state, "ddra stopped."),
        "",
        "ddra posted no proposal on this PR, and it will not push anything for this run.",
    ]
    if notice:
        lines += ["", f"**Note:** {notice}"]
    if diff_text:
        lines += [
            "",
            "<details>",
            f"<summary>{NOT_PUSHED}</summary>",
            "",
            *fenced_block(cap(visible(diff_text), MAX_CHARS), "diff"),  # a fence: nothing inside renders
            "",
            "</details>",
        ]
    elif diff_text == "":
        lines += ["", NO_DIFF]
    return "\n".join(lines) + "\n"
