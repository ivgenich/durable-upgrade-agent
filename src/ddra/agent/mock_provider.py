"""Scripted provider for $0 tests: replays a fixed list of turns and records what it was sent."""

from dataclasses import dataclass, field
from typing import Any

from ddra.agent.provider import ToolCall, Turn, Usage


def tool_turn(*calls: tuple[str, dict[str, Any]]) -> Turn:
    tc = [ToolCall(f"toolu_mock_{i}", name, args) for i, (name, args) in enumerate(calls)]
    content = [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in tc]
    return Turn("tool_use", content, tc, usage=Usage(100, 20), model="mock")


def final_turn(text: str) -> Turn:
    return Turn("end_turn", [{"type": "text", "text": text}], text=text, usage=Usage(100, 20), model="mock")


@dataclass
class MockProvider:
    script: list[Turn]
    calls: list[list[dict[str, Any]]] = field(default_factory=list)

    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        # The reply is chosen by how many assistant turns the conversation already has, not by a counter,
        # so a restarted process that replays recorded turns continues at the right place.
        index = sum(1 for m in messages if m.get("role") == "assistant")
        if index >= len(self.script):
            raise AssertionError("mock provider asked for more turns than scripted")
        self.calls.append(list(messages))
        return self.script[index]
