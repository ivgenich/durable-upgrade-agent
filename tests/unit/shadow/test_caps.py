"""The paid switch is off by default; the night and per-case caps stop spending."""

import pytest

from ddra.shadow import caps
from ddra.shadow.caps import CapError, Caps


def test_paid_is_off_unless_switch_and_key() -> None:
    assert not caps.paid_enabled({})
    assert not caps.paid_enabled({"DDRA_SHADOW_PAID": "1"})
    assert not caps.paid_enabled({"ANTHROPIC_API_KEY": "k"})
    assert not caps.paid_enabled({"DDRA_SHADOW_PAID": "true", "ANTHROPIC_API_KEY": "k"})
    assert not caps.paid_enabled({"DDRA_SHADOW_PAID": "1", "ANTHROPIC_API_KEY": ""})
    assert caps.paid_enabled({"DDRA_SHADOW_PAID": "1", "ANTHROPIC_API_KEY": "k"})


def test_defaults() -> None:
    limits = caps.from_env({})
    assert (limits.night_usd, limits.case_usd) == (3.0, 0.5)
    assert caps.from_env({"DDRA_SHADOW_NIGHT_USD": "1.5", "DDRA_SHADOW_CASE_USD": " "}).night_usd == 1.5


def test_a_case_starts_only_if_its_cap_fits() -> None:
    limits = Caps(3.0, 0.5)
    assert limits.may_start(0.0)
    assert limits.may_start(2.5)
    assert not limits.may_start(2.51)


@pytest.mark.parametrize(
    "env",
    [
        {"DDRA_SHADOW_NIGHT_USD": "0"},
        {"DDRA_SHADOW_NIGHT_USD": "300"},
        {"DDRA_SHADOW_CASE_USD": "-1"},
        {"DDRA_SHADOW_NIGHT_USD": "1", "DDRA_SHADOW_CASE_USD": "2"},
        {"DDRA_SHADOW_NIGHT_USD": "three"},
    ],
)
def test_bad_caps_are_refused(env: dict[str, str]) -> None:
    with pytest.raises(CapError):
        caps.from_env(env)
