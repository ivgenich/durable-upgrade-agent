"""Versioned model price files, shipped as package data so an installed wheel finds them."""

import json
from importlib import resources

from ddra.agent.pricing import PriceTable

DEFAULT_PRICE_FILE = "anthropic-2026-12-22.json"


def require_priced(prices: PriceTable, model: str) -> None:
    """Before a paid run: a model with no price would be called once, paid, and stop with no record."""
    if model not in prices.models:
        raise SystemExit(f"no price for {model} in {prices.version}: add it to a new file in src/ddra/pricing")


def load_prices(name: str = DEFAULT_PRICE_FILE) -> PriceTable:
    """The price table packaged as `name` (default: the current one)."""
    data = json.loads(resources.files(__name__).joinpath(name).read_text(encoding="utf-8"))
    return PriceTable(version=data["version"], models=data["models"])
