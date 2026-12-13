"""Repair-run state machine. The service never has a MERGED state: merging is always a human's act."""

from enum import StrEnum


class State(StrEnum):
    RECEIVED = "RECEIVED"
    PREFLIGHT = "PREFLIGHT"
    REPAIRING = "REPAIRING"
    VERIFYING = "VERIFYING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    PUBLISHING = "PUBLISHING"
    AWAITING_CI = "AWAITING_CI"
    AWAITING_REVIEW = "AWAITING_REVIEW"
    APPROVED_AWAITING_HUMAN_MERGE = "APPROVED_AWAITING_HUMAN_MERGE"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    FAILED = "FAILED"
    SUPERSEDED = "SUPERSEDED"
    CANCELLED = "CANCELLED"


TERMINAL: frozenset[State] = frozenset(
    {State.APPROVED_AWAITING_HUMAN_MERGE, State.NEEDS_HUMAN, State.FAILED, State.SUPERSEDED, State.CANCELLED}
)

# Any non-terminal state may also go to NEEDS_HUMAN, FAILED, SUPERSEDED or CANCELLED.
_FORWARD: dict[State, frozenset[State]] = {
    State.RECEIVED: frozenset({State.PREFLIGHT}),
    State.PREFLIGHT: frozenset({State.REPAIRING}),
    State.REPAIRING: frozenset({State.VERIFYING}),
    State.VERIFYING: frozenset({State.AWAITING_APPROVAL, State.PUBLISHING, State.REPAIRING}),
    State.AWAITING_APPROVAL: frozenset({State.PUBLISHING}),
    State.PUBLISHING: frozenset({State.AWAITING_CI}),
    State.AWAITING_CI: frozenset({State.AWAITING_REVIEW, State.REPAIRING}),
    State.AWAITING_REVIEW: frozenset({State.APPROVED_AWAITING_HUMAN_MERGE}),
}
_EXITS = frozenset({State.NEEDS_HUMAN, State.FAILED, State.SUPERSEDED, State.CANCELLED})


class IllegalTransitionError(ValueError):
    pass


def check_transition(current: State, target: State) -> None:
    if current in TERMINAL:
        raise IllegalTransitionError(f"{current} is terminal")
    if target not in _FORWARD.get(current, frozenset()) | _EXITS:
        raise IllegalTransitionError(f"{current} -> {target} is not allowed")
