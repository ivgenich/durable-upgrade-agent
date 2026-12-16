"""The paid switch and the spending caps for shadow repairs. Off unless the owner turns it on.

DDRA_SHADOW_PAID=1 and ANTHROPIC_API_KEY set     both are needed; either missing means no model call at all
DDRA_SHADOW_NIGHT_USD (default 3)               the most one night may spend; a case starts only if its own cap fits
DDRA_SHADOW_CASE_USD (default 0.5)              the most one case may spend (the agent loop's budget)
Both caps must be positive, the case cap at most the night cap, and the night cap at most MAX_NIGHT_USD, so a typo
cannot set a large budget.
"""

from collections.abc import Mapping
from dataclasses import dataclass

PAID_SWITCH = "DDRA_SHADOW_PAID"
NIGHT_ENV = "DDRA_SHADOW_NIGHT_USD"
CASE_ENV = "DDRA_SHADOW_CASE_USD"
KEY_ENV = "ANTHROPIC_API_KEY"
DEFAULT_NIGHT_USD = 3.0
DEFAULT_CASE_USD = 0.5
MAX_NIGHT_USD = 20.0


class CapError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Caps:
    night_usd: float = DEFAULT_NIGHT_USD
    case_usd: float = DEFAULT_CASE_USD

    def __post_init__(self) -> None:
        if not 0 < self.case_usd <= self.night_usd <= MAX_NIGHT_USD:
            raise CapError(f"need 0 < case cap ({self.case_usd}) <= night cap ({self.night_usd}) <= {MAX_NIGHT_USD}")

    def may_start(self, spent_usd: float) -> bool:
        """A case starts only if it cannot take the night past its cap, even at its own full cap."""
        return spent_usd + self.case_usd <= self.night_usd + 1e-9


def _usd(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise CapError(f"{name}={raw!r} is not a number") from exc


def from_env(env: Mapping[str, str]) -> Caps:
    return Caps(_usd(env, NIGHT_ENV, DEFAULT_NIGHT_USD), _usd(env, CASE_ENV, DEFAULT_CASE_USD))


def paid_enabled(env: Mapping[str, str]) -> bool:
    """True only when the switch is exactly "1" and a key is present."""
    return env.get(PAID_SWITCH, "") == "1" and bool(env.get(KEY_ENV, ""))
