"""The scripted model, priced as a real one: every reply says `claude-sonnet-5-5`, so each call has a real price and
a real worst case. Every call the "API" receives is appended to a log file first: that is the real spend, counted
outside our bookkeeping, even for a call whose process is killed right after it."""

import dataclasses
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ddra.agent.mock_provider import MockProvider
from ddra.agent.provider import Turn

MODEL = "claude-sonnet-5-5"


@dataclass
class PricedScript:
    script: list[Turn]
    call_log: Path
    model: str = MODEL
    max_tokens: int = 2_000
    inner: MockProvider = field(init=False)

    def __post_init__(self) -> None:
        self.inner = MockProvider(self.script)

    def count_input_tokens(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> int:
        return 5_000

    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        turn = self.inner.complete(system=system, tools=tools, messages=messages)
        with self.call_log.open("a") as f:  # billed: the API has the request
            f.write(f"{sum(1 for m in messages if m.get('role') == 'assistant') + 1}\n")
        return dataclasses.replace(turn, model=self.model, request_id=f"req_{uuid.uuid4().hex}")
