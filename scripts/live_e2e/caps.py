"""Model spend caps: one per scenario, one for the whole matrix (at most $3). Pure: the driver feeds it numbers.

The service enforces its own limits too: each scenario's service gets DDRA_BUDGET_USD_PER_RUN and
DDRA_BUDGET_USD_PER_DAY (on its fresh database the day cap is the scenario cap). This ledger is the matrix's own
stop: it refuses a scenario whose cap does not fit in what is left, and turns red, stopping the matrix, when a
scenario spent its whole cap or a scripted one spent anything.
"""

from dataclasses import dataclass, field

from scripts.live_e2e.scenarios import SERVICE_FLOOR_USD, TOTAL_CAP_USD, Scenario

GREEN, RED = "green", "red"


def service_budget(scenario: Scenario, remaining_usd: float) -> float:
    """The per-run and per-day budget the scenario's service runs with: its cap, never more than what is left, and
    at least the floor the settings accept (a scripted run makes no paid call)."""
    return max(SERVICE_FLOOR_USD, min(scenario.cap_usd, remaining_usd))


@dataclass
class SpendLedger:
    total_cap_usd: float
    spent: dict[str, float] = field(default_factory=dict)
    red_reason: str | None = None

    def __post_init__(self) -> None:
        if not 0 < self.total_cap_usd <= TOTAL_CAP_USD:
            raise ValueError(f"the total cap must be above $0 and at most ${TOTAL_CAP_USD:g}")

    @property
    def total(self) -> float:
        return round(sum(self.spent.values()), 6)

    @property
    def remaining(self) -> float:
        return round(self.total_cap_usd - self.total, 6)

    def can_start(self, scenario: Scenario) -> str | None:
        """None, or why the scenario may not start (the matrix is red, or its cap does not fit)."""
        if self.red_reason is not None:
            return f"the matrix is red: {self.red_reason}"
        if scenario.cap_usd > self.remaining:
            return f"scenario {scenario.id} cap ${scenario.cap_usd:g} is above the ${self.remaining:g} left"
        return None

    def add(self, scenario: Scenario, usd: float) -> str:
        """Record what the scenario spent (paid usage plus calls held in flight); GREEN or RED."""
        self.spent[scenario.id] = round(usd, 6)
        if not scenario.real and usd > 0:
            self.red_reason = f"scenario {scenario.id} is scripted but spent ${usd:g}"
        elif scenario.real and usd >= scenario.cap_usd:
            self.red_reason = f"scenario {scenario.id} spent ${usd:g}, its whole ${scenario.cap_usd:g} cap"
        elif self.total >= self.total_cap_usd:
            self.red_reason = f"the matrix spent ${self.total:g}, its whole ${self.total_cap_usd:g} cap"
        return RED if self.red_reason else GREEN
