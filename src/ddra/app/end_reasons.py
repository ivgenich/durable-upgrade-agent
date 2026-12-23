"""The `reason` label of ddra_runs_ended_by_reason_24h (app/run_metrics.py): why a run ended, from a fixed set.

The set is built from our own lists: every ending that has a next step for the reader (approval/next_steps.py, whose
test reads the endings from the workflow's source), every gate code (app/gate_codes.py) and the repair agent's
outcomes. A new ending gets its label with its next step. A reason read from the database that is not in the set
is folded: `internal_error:<type>` counts as `internal_error`, another `agent_*` as `agent_other`, anything else as
`other`. So the number of series cannot grow with use, and no text from an error, a repository or a model can become
a label.
"""

from typing import get_args

from ddra.agent.loop import Outcome
from ddra.app import gate_codes
from ddra.approval.next_steps import NEXT_STEP

NONE = "none"  # the row has no reason
OTHER = "other"
INTERNAL_ERROR = "internal_error"
AGENT_OTHER = "agent_other"

# workflows/pr_workflow.py: f"agent_{outcome}" for a repair round that did not end `done`.
AGENT = frozenset(f"agent_{o}" for o in get_args(Outcome) if o != "done") | {"agent_install_failed"}
KNOWN = frozenset(NEXT_STEP) | gate_codes.CAN_BLOCK | AGENT
_FAMILIES = (("internal_error:", INTERNAL_ERROR), ("agent_", AGENT_OTHER))

LABELS = tuple(sorted(KNOWN | {NONE, OTHER} | {family for _, family in _FAMILIES}))


def label(reason: str | None) -> str:
    """The label one recorded reason counts under: always one of LABELS."""
    if not reason:
        return NONE
    if reason in KNOWN:
        return reason
    return next((family for prefix, family in _FAMILIES if reason.startswith(prefix)), OTHER)
