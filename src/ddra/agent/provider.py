"""The model boundary. The loop talks to a Provider; tests use a scripted one, production the Anthropic SDK.

Messages are kept as plain JSON-able dicts so a turn can be stored by a durable step and replayed unchanged
(thinking blocks included, byte for byte).
"""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

StopReason = Literal["end_turn", "tool_use", "max_tokens", "refusal", "pause_turn", "other"]
# The text of the "other" turn a provider returns for a call the client gave up on (anthropic_provider).
TIMEOUT_TEXT = "the model call timed out; it is counted at its worst case"
# What the loop tells the model after the first timeout in a round, before it reserves and calls once more.
TIMEOUT_RETRY_TEXT = "Your previous request timed out before a reply came back. Continue where you were."
MAX_TIMEOUTS = 2  # the second timeout in a round ends it


def timeouts(messages: list[dict[str, Any]]) -> int:
    """Timed-out calls so far in this conversation (their assistant turns hold only TIMEOUT_TEXT)."""
    return sum(
        1
        for m in messages
        if m.get("role") == "assistant" and m.get("content") == [{"type": "text", "text": TIMEOUT_TEXT}]
    )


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
    """A provider that can count a request's input tokens before sending it (for the budget's reservation).

    Both numbers bound what one call can bill, every attempt the call can make included: `max_tokens` the output,
    `count_input_tokens` the input (anthropic_provider: the refusal fallback is a second attempt)."""

    model: str

    @property
    def max_tokens(self) -> int: ...

    def count_input_tokens(
        self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> int: ...
