"""The model boundary. The loop talks to a Provider; tests use a scripted one, production the Anthropic SDK.

Messages are kept as plain JSON-able dicts so a turn can be stored by a durable step and replayed unchanged
(thinking blocks included, byte for byte).
"""

import re
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast, runtime_checkable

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


_SURROGATE = re.compile("[\ud800-\udfff]")  # in a Python str every surrogate is a lone one


def valid_unicode(value: Any) -> Any:
    """The value with every lone surrogate in its strings and keys replaced by U+FFFD (a new value; the input is
    not changed). A request holding a lone surrogate cannot be encoded as UTF-8, so the next model call would fail."""
    if isinstance(value, str):
        return _SURROGATE.sub("\ufffd", value)
    if isinstance(value, list):
        return [valid_unicode(v) for v in value]
    if isinstance(value, dict):
        return {valid_unicode(k): valid_unicode(v) for k, v in value.items()}
    return value


def has_lone_surrogate(value: Any) -> bool:
    """True if any string or key in the value holds a lone surrogate (such as "\\ud800")."""
    if isinstance(value, str):
        return _SURROGATE.search(value) is not None
    if isinstance(value, list):
        return any(has_lone_surrogate(v) for v in value)
    if isinstance(value, dict):
        return any(has_lone_surrogate(k) or has_lone_surrogate(v) for k, v in value.items())
    return False


def history_content(content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """An assistant turn's blocks as they go back into the conversation, with valid_unicode applied, so a lone
    surrogate in a tool input does not break the next request. Pure, so a replay builds the same history. The tool
    batch checks the raw input first and answers such a call with a tool error (tool_batch.py).

    Thinking blocks are passed unchanged on purpose: the API checks their signature, and any edit breaks it. A
    thinking block that held a lone surrogate would make the next request fail to encode, and the run would end
    with an internal error, pushing nothing. The API's own thinking text is not expected to hold one."""
    return [b if b.get("type") in ("thinking", "redacted_thinking") else valid_unicode(b) for b in content]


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


def within_attempts(provider: Provider, attempts: int | None) -> Provider:
    """The provider held to the model attempts a call's reservation covers (AnthropicProvider.within). One that makes a
    single attempt (the scripted model) is returned as it is."""
    held = getattr(provider, "within", None)
    return cast(Provider, held(attempts)) if callable(held) else provider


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
