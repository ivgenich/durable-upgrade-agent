"""Refuse to start ddra-serve or ddra-live with a model that has no price.

Without a price a call's worst case is not known. Such a run used to pay for one call at a fixed charge and then stop
as `budget` (workflows/repair_round.py). Now neither command starts. The check reads the packaged price file only: it
calls nothing, so an Anthropic outage never stops a start. `ddra-admin doctor` says the same (doctor/checks_model.py).
"""

from ddra.agent.pricing import PriceTable
from ddra.pricing import load_prices

WHAT_NOW = "Set {setting} to one of them. A new price needs a new ddra release (docs/OPERATIONS.md, Settings)"


class ModelNotPricedError(RuntimeError):
    """The message names the model, the models with a price, and what to do."""


def why_unpriced(model: str, prices: PriceTable) -> str | None:
    """None: the model has a price."""
    if model in prices.models:
        return None
    return (
        f"the model {model} has no price in {prices.version}. Models with a price: {', '.join(sorted(prices.models))}"
    )


def check(model: str, *, setting: str = "DDRA_MODEL", prices: PriceTable | None = None) -> None:
    """Raise ModelNotPricedError for a model with no price. `setting`: where the operator gave the name."""
    if why := why_unpriced(model, prices or load_prices()):
        raise ModelNotPricedError(f"{why}. {WHAT_NOW.format(setting=setting)}")
