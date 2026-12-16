"""The `declare_removed_test` tool: the agent says a test was removed on purpose, and why.

Pure and in memory, like the file tools: a replay that feeds the same recorded model turns makes the same
declarations, and the round returns them in its recorded output (workflows/repair_round.py). What a declaration
does is decided outside the model (verification.declared, outcomes.compare, verification.warnings): it can only send
a run to a person, never make it pass.
"""

from collections.abc import Sequence
from typing import Any

from ddra.verification.declared import MAX_DECLARED, problem

NAME = "declare_removed_test"


def run(args: dict[str, Any], earlier: Sequence[dict[str, str]]) -> tuple[str, bool, dict[str, str] | None]:
    """(result text, is_error, the declaration to keep or None). `earlier`: this round's declarations so far."""
    test_id, reason = args.get("test_id"), args.get("reason")
    if (why := problem(test_id, reason)) is not None:
        return why, True, None
    assert isinstance(test_id, str)
    assert isinstance(reason, str)
    if any(d["test_id"] == test_id for d in earlier):
        return f"{test_id} is already declared; the earlier reason is kept", True, None
    if len(earlier) >= MAX_DECLARED:
        return f"at most {MAX_DECLARED} tests can be declared removed in one round", True, None
    text = (
        f"noted: {test_id}. A person will see this removal and your reason before anything is pushed; under "
        "automatic push it stops the run."
    )
    return text, False, {"test_id": test_id, "reason": reason}
