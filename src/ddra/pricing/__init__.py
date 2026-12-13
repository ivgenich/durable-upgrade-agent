"""Versioned model price files, shipped as package data so an installed wheel finds them."""

import json
from importlib import resources

from ddra.agent.pricing import PriceTable

DEFAULT_PRICE_FILE = "anthropic-2026-12-13.json"


def load_prices(name: str = DEFAULT_PRICE_FILE) -> PriceTable:
    """The price table packaged as `name` (default: the current one)."""
    data = json.loads(resources.files(__name__).joinpath(name).read_text(encoding="utf-8"))
    return PriceTable(version=data["version"], models=data["models"])
