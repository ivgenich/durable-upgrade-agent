"""Price table (USD per million tokens), snapshot of the Anthropic price list on 2026-12-13.

Cache writes are billed at 1.25x input (5-minute TTL), cache reads at the listed rate.
"""

from dataclasses import dataclass

PRICING_VERSION = "anthropic-2026-12-13"


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cache_read: float

    @property
    def cache_write(self) -> float:
        return self.input * 1.25


PRICES: dict[str, Price] = {
    "claude-sonnet-5-5": Price(input=2.00, output=10.00, cache_read=0.10),
    "claude-haiku-5-5": Price(input=0.10, output=0.50, cache_read=0.01),
    "claude-opus-5-5": Price(input=4.00, output=20.00, cache_read=0.20),
}


def cost_usd(model: str, usage: object) -> float:
    price = PRICES[model]
    tokens = {
        "input": getattr(usage, "input_tokens", 0) or 0,
        "output": getattr(usage, "output_tokens", 0) or 0,
        "cache_read": getattr(usage, "cache_read_input_tokens", 0) or 0,
        "cache_write": getattr(usage, "cache_creation_input_tokens", 0) or 0,
    }
    return (
        tokens["input"] * price.input
        + tokens["output"] * price.output
        + tokens["cache_read"] * price.cache_read
        + tokens["cache_write"] * price.cache_write
    ) / 1_000_000
