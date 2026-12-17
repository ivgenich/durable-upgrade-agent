"""The matrix's spend caps: at most $3 in all, a scenario starts only if its cap fits, red stops the matrix."""

import pytest

from scripts.live_e2e import caps
from scripts.live_e2e.scenarios import SCENARIOS, SERVICE_FLOOR_USD, TOTAL_CAP_USD, select


def test_the_total_cap_is_at_most_three_dollars() -> None:
    with pytest.raises(ValueError, match="at most"):
        caps.SpendLedger(3.01)
    with pytest.raises(ValueError, match="above"):
        caps.SpendLedger(0)
    assert sum(s.cap_usd for s in select("all")) <= TOTAL_CAP_USD


def test_a_scripted_scenario_that_spends_anything_is_red() -> None:
    ledger = caps.SpendLedger(3)
    assert ledger.add(SCENARIOS["07"], 0.0) == caps.GREEN
    assert ledger.add(SCENARIOS["04"], 0.002) == caps.RED
    assert ledger.can_start(SCENARIOS["01"]) == "the matrix is red: scenario 04 is scripted but spent $0.002"


def test_a_real_scenario_that_spends_its_cap_is_red() -> None:
    ledger = caps.SpendLedger(3)
    assert ledger.add(SCENARIOS["01"], 0.0186) == caps.GREEN
    assert ledger.add(SCENARIOS["02"], 0.5) == caps.RED


def test_a_cap_that_does_not_fit_is_refused() -> None:
    ledger = caps.SpendLedger(0.6)
    ledger.add(SCENARIOS["01"], 0.2)
    assert ledger.can_start(SCENARIOS["02"]) == "scenario 02 cap $0.5 is above the $0.4 left"
    assert ledger.can_start(SCENARIOS["07"]) is None


def test_the_service_budget_is_the_cap_bounded_by_what_is_left() -> None:
    assert caps.service_budget(SCENARIOS["01"], 3.0) == 0.5
    assert caps.service_budget(SCENARIOS["01"], 0.3) == 0.3
    assert caps.service_budget(SCENARIOS["07"], 3.0) == SERVICE_FLOOR_USD
