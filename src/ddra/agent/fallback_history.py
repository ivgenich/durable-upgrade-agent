"""A conversation as it is sent with the refusal fallback off.

A reply the fallback model gave holds a `fallback` block, and the API takes that block back only with the fallback
beta. With DDRA_MODEL_FALLBACK turned off while a run is in flight, its recorded turns may hold one. So it is left out,
and every thinking block with it: the API ties a thinking block to what came before it and refuses one whose earlier
turns changed. The model loses that reasoning, not the work: texts, tool calls and tool results stay. A conversation
with no such block is sent as it is. Pure, so each call of a conversation leaves out the same blocks.
"""

from typing import Any

FALLBACK_BLOCK = "fallback"
LEFT_OUT = frozenset({FALLBACK_BLOCK, "thinking", "redacted_thinking"})
EMPTY = {"type": "text", "text": "(no text)"}  # a turn must keep some content


def _is(block: Any, kinds: frozenset[str]) -> bool:
    return isinstance(block, dict) and block.get("type") in kinds


def _blocks(message: dict[str, Any]) -> list[Any]:
    content = message.get("content")
    return content if message.get("role") == "assistant" and isinstance(content, list) else []


def without_fallback(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The input is not changed."""
    if not any(_is(b, frozenset({FALLBACK_BLOCK})) for m in messages for b in _blocks(m)):
        return messages
    return [
        {**m, "content": [b for b in blocks if not _is(b, LEFT_OUT)] or [EMPTY]} if (blocks := _blocks(m)) else m
        for m in messages
    ]
