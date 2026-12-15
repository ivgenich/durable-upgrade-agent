"""The model boundary. The loop talks to a Provider; tests use a scripted one, production the Anthropic SDK.

Messages are kept as plain JSON-able dicts so a turn can be stored by a durable step and replayed unchanged
(thinking blocks included, byte for byte).
"""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

StopReason = Literal["end_turn", "tool_use", "max_tokens", "refusal", "pause_turn", "other"]
# The text of the "other" turn a provider returns for a call the client gave up on (anthropic_provider).
TIMEOUT_TEXT = "the model call timed out; it is counted at its worst case and not retried"


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True)
class Turn:
    """One model response, already reduced to what the loop and the ledger need."""

    stop_reason: StopReason
    content: list[dict[str, Any]]  # raw assistant content blocks, appended to history as-is
    tool_calls: list[ToolCall] = field(default_factory=list)
    text: str = ""
    usage: Usage = Usage()
    model: str = ""
    request_id: str | None = None
    refusal_category: str | None = None


class Provider(Protocol):
    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn: ...


@runtime_checkable
class TokenCounter(Protocol):
    """A provider that can count a request's input tokens before sending it (for the budget's reservation)."""

    model: str
    max_tokens: int

    def count_input_tokens(
        self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> int: ...
