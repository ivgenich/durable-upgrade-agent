"""Tries are spaced out and refusals are counted: never a hot loop."""

from ddra.status_check.backoff import FIRST_DELAY_S, MAX_DELAY_S, MAX_REFUSALS, Backoff


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def test_delays_double_up_to_the_cap_and_an_outage_is_never_given_up() -> None:
    clock = Clock()
    b = Backoff(clock)
    waits = []
    for _ in range(10):
        assert b.failed("r", refused=False) is False
        start = clock.now
        while not b.ready("r", "acme/widget"):
            clock.now += 1
        waits.append(clock.now - start)
    assert waits[:3] == [FIRST_DELAY_S, 60, 120]
    assert waits[-1] == MAX_DELAY_S


def test_a_write_is_left_after_a_few_refusals() -> None:
    b = Backoff(Clock())
    assert [b.failed("r", refused=True) for _ in range(MAX_REFUSALS)] == [False] * (MAX_REFUSALS - 1) + [True]


def test_a_pause_holds_every_repo_of_that_owner_only() -> None:
    clock = Clock()
    b = Backoff(clock)
    b.pause_account("Acme/widget", 60)
    assert not b.ready("r1", "acme/other")
    assert b.ready("r2", "beta/widget")
    clock.now = 60
    assert b.ready("r1", "acme/other")
