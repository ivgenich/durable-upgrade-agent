"""Provider on the Anthropic SDK: Sonnet 5.5 by default, prompt caching on, server-side refusal fallback on."""

from dataclasses import dataclass
from typing import Any, cast

import anthropic

from ddra.agent.provider import StopReason, ToolCall, Turn, Usage

FALLBACK_BETA = "server-side-fallback-2026-07-01"
REQUEST_TIMEOUT_S = 300.0


def make_client(*, api_key: str | None = None, sdk_retries: int = 0) -> anthropic.Anthropic:
    """The service retries transient errors itself, inside the recorded model step (workflows/model_retry.py), so
    the SDK's own retries are off by default: otherwise one turn could make up to 18 attempts, each a possible
    charge nobody records. The benchmarks have no step-level retry and pass `sdk_retries=2`.

    `api_key` None: the SDK reads ANTHROPIC_API_KEY from the process environment. The service passes the key from
    Settings, so a key that is only in `.env` still reaches the SDK."""
    return anthropic.Anthropic(api_key=api_key, max_retries=sdk_retries, timeout=REQUEST_TIMEOUT_S)


_KNOWN_STOPS = {"end_turn", "tool_use", "max_tokens", "refusal", "pause_turn"}


@dataclass
class AnthropicProvider:
    client: anthropic.Anthropic
    model: str = "claude-sonnet-5-5"
    effort: str = "medium"
    max_tokens: int = 16000

    def count_input_tokens(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> int:
        """The API's count for this request (free; the API calls it an estimate, so callers add a margin). The plain
        endpoint, no betas: the server-side-fallback beta is a property of the create call, not of the count."""
        resp = self.client.messages.count_tokens(
            model=self.model,
            system=system,
            tools=cast(Any, tools),
            messages=cast(Any, messages),
        )
        return int(resp.input_tokens)

    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        """Usage is read from the top-level `usage` only. When the server-side fallback answers a turn, the attempt
        that declined it (an entry in `usage.iterations`) is not added; whether it is billed was not checked."""
        resp = self.client.beta.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            tools=cast(Any, tools),
            messages=cast(Any, messages),
            output_config=cast(Any, {"effort": self.effort}),
            cache_control={"type": "ephemeral"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        content = [block.to_dict() for block in resp.content]
        calls = [ToolCall(b.id, b.name, dict(b.input)) for b in resp.content if b.type == "tool_use"]
        text = "\n".join(b.text for b in resp.content if b.type == "text")
        stop = resp.stop_reason if resp.stop_reason in _KNOWN_STOPS else "other"
        details = getattr(resp, "stop_details", None)
        u = resp.usage
        return Turn(
            stop_reason=cast(StopReason, stop),
            content=content,
            tool_calls=calls,
            text=text,
            usage=Usage(
                input_tokens=u.input_tokens,
                output_tokens=u.output_tokens,
                cache_read_tokens=u.cache_read_input_tokens or 0,
                cache_write_tokens=u.cache_creation_input_tokens or 0,
            ),
            model=resp.model,
            request_id=resp._request_id,
            refusal_category=getattr(details, "category", None) if details else None,
        )
