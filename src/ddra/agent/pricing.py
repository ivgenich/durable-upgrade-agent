"""Cost of one model call from a versioned price file. The version is stored with every usage row.

A call is priced by the model the reply names; if the table does not know that id (a new snapshot, an alias),
by the model that was requested. A call neither prices is never $0: `UnpricedModelError` is raised, and the
caller stops spending. Only the scripted test model is free, and only when no real model was requested.

A model may have a second rate card for long prompts: `long_above` (prompt tokens: input + cache read + cache
write) and `long_input`, `long_output`, `long_cache_read`. A prompt longer than `long_above` is priced at those
rates (Haiku 5.5: from 100K tokens on).
"""

import json
from dataclasses import dataclass
from pathlib import Path

from ddra.agent.provider import Turn, Usage

CACHE_WRITE_MULTIPLIER = 1.25
SCRIPTED_MODELS = frozenset({"mock"})  # MockProvider: no API is called, nothing is paid


class UnpricedModelError(KeyError):
    """Neither the reply's model nor the requested model is in the price table."""


@dataclass(frozen=True)
class PriceTable:
    version: str
    models: dict[str, dict[str, float]]

    @classmethod
    def load(cls, path: Path) -> PriceTable:
        data = json.loads(path.read_text())
        return cls(version=data["version"], models=data["models"])

    def cost_usd(self, model: str, usage: Usage) -> float:
        if model not in self.models:
            raise UnpricedModelError(f"no price for {model} in {self.version}")
        prompt = usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens
        p = _rates(self.models[model], prompt)
        return (
            usage.input_tokens * p["input"]
            + usage.output_tokens * p["output"]
            + usage.cache_read_tokens * p["cache_read"]
            + usage.cache_write_tokens * p["input"] * CACHE_WRITE_MULTIPLIER
        ) / 1_000_000

    def worst_case_usd(self, model: str, *, input_tokens: int, max_output_tokens: int) -> float:
        """The most one call can cost: every input token at the dearest input rate (a cache write, 1.25x) and the
        full `max_output_tokens` (thinking included) at the output rate, on the long-prompt card when the input is
        long enough for it."""
        if model not in self.models:
            raise UnpricedModelError(f"no price for {model} in {self.version}")
        p = _rates(self.models[model], input_tokens)
        dearest_input = max(p["input"] * CACHE_WRITE_MULTIPLIER, p["input"], p["cache_read"])
        return (input_tokens * dearest_input + max_output_tokens * p["output"]) / 1_000_000

    def turn_cost(self, turn: Turn, *, requested: str | None) -> float:
        """The one pricing rule for the workflow and the benchmark alike (see the module doc)."""
        for model in (turn.model, requested):
            if model and model in self.models:
                return self.cost_usd(model, turn.usage)
        if requested is None and turn.model in SCRIPTED_MODELS:
            return 0.0
        raise UnpricedModelError(
            f"no price for reply model {turn.model!r} or requested {requested!r} in {self.version}"
        )


def _rates(row: dict[str, float], prompt_tokens: int) -> dict[str, float]:
    """The row's rates for a prompt of this length: its long-prompt card past `long_above`, else its own."""
    above = row.get("long_above")
    if above is None or prompt_tokens <= above:
        return row
    return {"input": row["long_input"], "output": row["long_output"], "cache_read": row["long_cache_read"]}
