from itertools import pairwise

import pytest

from ddra.workflows.states import TERMINAL, IllegalTransitionError, State, check_transition


def test_happy_path_is_allowed() -> None:
    path = [
        State.RECEIVED,
        State.PREFLIGHT,
        State.REPAIRING,
        State.VERIFYING,
        State.AWAITING_APPROVAL,
        State.PUBLISHING,
        State.AWAITING_CI,
        State.AWAITING_REVIEW,
        State.APPROVED_AWAITING_HUMAN_MERGE,
    ]
    for current, target in pairwise(path):
        check_transition(current, target)


@pytest.mark.parametrize("current", sorted(set(State) - TERMINAL))
def test_any_active_state_can_hand_over_to_a_human(current: State) -> None:
    check_transition(current, State.NEEDS_HUMAN)


@pytest.mark.parametrize("current", sorted(TERMINAL))
def test_terminal_states_never_move(current: State) -> None:
    with pytest.raises(IllegalTransitionError):
        check_transition(current, State.REPAIRING)


def test_cannot_publish_without_verification() -> None:
    with pytest.raises(IllegalTransitionError):
        check_transition(State.REPAIRING, State.PUBLISHING)


def test_there_is_no_merged_state() -> None:
    assert not any(s.value == "MERGED" for s in State)


def test_there_is_no_second_repair_round_yet() -> None:
    """Multi-round repair is future work: nothing moves back to REPAIRING."""
    for current in (State.VERIFYING, State.AWAITING_CI):
        with pytest.raises(IllegalTransitionError):
            check_transition(current, State.REPAIRING)
