"""Turn <-> plain dict, so a model turn can be a durable step's recorded output."""

from dataclasses import asdict
from typing import Any

from ddra.agent.provider import ToolCall, Turn, Usage


def to_dict(turn: Turn) -> dict[str, Any]:
    return asdict(turn)


def from_dict(data: dict[str, Any]) -> Turn:
    return Turn(
        stop_reason=data["stop_reason"],
        content=data["content"],
        tool_calls=[ToolCall(**c) for c in data["tool_calls"]],
        text=data["text"],
        usage=Usage(**data["usage"]),
        model=data["model"],
        request_id=data["request_id"],
        refusal_category=data["refusal_category"],
    )
