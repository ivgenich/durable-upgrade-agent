"""Provider on the Anthropic SDK: Sonnet 5.5 by default, prompt caching on, server-side refusal fallback on unless
DDRA_MODEL_FALLBACK=false."""

import hashlib
import json
import logging
import math
import os
from dataclasses import dataclass, field, replace
from typing import Any, cast

import anthropic

from ddra.agent.fallback_history import without_fallback
from ddra.agent.provider import TIMEOUT_TEXT, StopReason, ToolCall, Turn, Usage

log = logging.getLogger(__name__)

# Always passed to the SDK, so ANTHROPIC_BASE_URL in the environment (a stray or inherited variable) cannot send the
# code and the API key to another host. The service supports only the Anthropic API itself.
API_BASE_URL = "https://api.anthropic.com"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
REQUEST_TIMEOUT_S = 300.0
# The input bound of a timed-out call: the same margin the reservation adds to the API's count
# (workflows/reserve_steps.input_bound), so the call is charged what was reserved for it.
COUNT_MARGIN = 1.05
COUNT_SLACK_TOKENS = 1_000
_COUNT_CACHE = 64  # recent counts kept, by request


def make_client(*, api_key: str | None = None, sdk_retries: int = 0) -> anthropic.Anthropic:
    """The service retries transient errors itself, inside the recorded model step (workflows/model_retry.py), so
    the SDK's own retries are off by default: otherwise one turn could make up to 18 attempts, each a possible
    charge nobody records. The benchmarks have no step-level retry and pass `sdk_retries=2`.

    `api_key` None: the SDK reads ANTHROPIC_API_KEY from the process environment. The service passes the key from
    Settings, so a key that is only in `.env` still reaches the SDK.

    The base URL is always API_BASE_URL: the SDK would otherwise take ANTHROPIC_BASE_URL from the environment."""
    other = os.environ.get("ANTHROPIC_BASE_URL", "").strip()
    if other and other.rstrip("/").lower() != API_BASE_URL:
        log.warning("ANTHROPIC_BASE_URL is set; ignored, the service calls %s only", API_BASE_URL)
    return anthropic.Anthropic(
        api_key=api_key, base_url=API_BASE_URL, max_retries=sdk_retries, timeout=REQUEST_TIMEOUT_S
    )


_KNOWN_STOPS = {"end_turn", "tool_use", "max_tokens", "refusal", "pause_turn"}
_BILLED_ITERATIONS = {"message", "fallback_message"}


def _messages_key(messages: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(messages, sort_keys=True, default=str).encode()).hexdigest()


def local_estimate(system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> int:
    """One token per 3 characters of the whole request, as workflows/reserve_steps.local_estimate."""
    text = json.dumps({"system": system, "tools": tools, "messages": messages}, ensure_ascii=False)
    return math.ceil(len(text) / 3)


def billed_usage(u: Any) -> Usage:
    """The call's usage, every attempt included. With the server-side fallback, top-level `usage` covers only the
    attempt that produced the reply; `usage.iterations` lists each attempt (a declined one as a `message` entry,
    the one that served it as `fallback_message`). When iterations are present their sum is taken, field by field
    never below the top-level figure, so a declined attempt is charged too (R3-07)."""
    top = Usage(
        input_tokens=u.input_tokens,
        output_tokens=u.output_tokens,
        cache_read_tokens=u.cache_read_input_tokens or 0,
        cache_write_tokens=u.cache_creation_input_tokens or 0,
    )
    items = [i for i in (getattr(u, "iterations", None) or []) if getattr(i, "type", None) in _BILLED_ITERATIONS]
    if not items:
        return top

    def total(name: str) -> int:
        return sum(int(getattr(i, name, 0) or 0) for i in items)

    return Usage(
        input_tokens=max(top.input_tokens, total("input_tokens")),
        output_tokens=max(top.output_tokens, total("output_tokens")),
        cache_read_tokens=max(top.cache_read_tokens, total("cache_read_input_tokens")),
        cache_write_tokens=max(top.cache_write_tokens, total("cache_creation_input_tokens")),
    )


@dataclass
class AnthropicProvider:
    """`reply_max_tokens` is what one reply may hold. With the refusal fallback on, one call can bill two attempts:
    a reply the model declines part-way (billed at normal rates) and the fallback model's full reply. So what the
    reservation reads (`max_tokens`, `count_input_tokens`) covers every attempt: the run's cap holds even then."""

    client: anthropic.Anthropic
    model: str = "claude-sonnet-5-5"
    effort: str = "medium"
    reply_max_tokens: int = 16000
    fallback: bool = True  # the server-side refusal fallback (FALLBACK_BETA)
    _counted: dict[str, int] = field(default_factory=dict, repr=False, compare=False)

    @property
    def attempts(self) -> int:
        """Model attempts one call can bill: the reply, plus the fallback's when it is on."""
        return 2 if self.fallback else 1

    def within(self, attempts: int | None) -> AnthropicProvider:
        """This provider, held to the attempts a recorded reservation covers (None: not recorded, no limit). A call
        reserved with the fallback off and made after a restart with it on is made without it, so it cannot bill more
        than was reserved."""
        if attempts is None or attempts >= self.attempts:
            return self
        return replace(self, fallback=False, _counted={})  # counts are per call, all attempts included

    @property
    def max_tokens(self) -> int:
        """Output tokens one call can bill, every attempt included (the reservation reads this)."""
        return self.reply_max_tokens * self.attempts

    def per_call_input(self, counted: int) -> int:
        """Input tokens one call can bill: the request once per attempt, plus the reservation's fixed slack for each
        extra attempt, so the reservation's margin (reserve_steps.input_bound) covers every attempt."""
        return counted * self.attempts + COUNT_SLACK_TOKENS * (self.attempts - 1)

    def _sent(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return messages if self.fallback else without_fallback(messages)

    def count_input_tokens(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> int:
        """The input one call can bill (per_call_input), from the API's count for this request (free; the API calls
        it an estimate, so callers add a margin). The plain endpoint, no betas: the fallback beta is a property of
        the create call, not of the count."""
        resp = self.client.messages.count_tokens(
            model=self.model,
            system=system,
            tools=cast(Any, tools),
            messages=cast(Any, self._sent(messages)),
        )
        counted = self.per_call_input(int(resp.input_tokens))
        self._counted[_messages_key(messages)] = counted  # what the reservation saw, for a call that times out
        while len(self._counted) > _COUNT_CACHE:
            self._counted.pop(next(iter(self._counted)))
        return counted

    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        """Usage counts every attempt the API lists, a declined fallback attempt included (billed_usage).

        A request the client gave up on (REQUEST_TIMEOUT_S) may still have been billed, and nothing says how much.
        So it is not raised for the step to retry unrecorded: it comes back as a turn (stop "other", TIMEOUT_TEXT)
        charged at its worst case, the same amount its reservation held: the reservation's input bound at the
        cache-write rate and max_tokens of output (both cover the fallback attempt), once per attempt the SDK made.
        The usage row and the run's cap include it. The loop then reserves again and calls once more; a second
        timeout in the round ends it (loop.run_round): each attempt is paid out of its own reservation (R3-08)."""
        extra: dict[str, Any] = {"betas": [FALLBACK_BETA], "fallbacks": "default"} if self.fallback else {}
        try:
            resp = self.client.beta.messages.create(
                model=self.model,
                max_tokens=self.reply_max_tokens,
                system=system,
                tools=cast(Any, tools),
                messages=cast(Any, self._sent(messages)),
                output_config=cast(Any, {"effort": self.effort}),
                cache_control={"type": "ephemeral"},
                **extra,
            )
        except anthropic.APITimeoutError:
            return self._timed_out(system=system, tools=tools, messages=messages)
        content = [block.to_dict() for block in resp.content]
        calls = [ToolCall(b.id, b.name, dict(b.input)) for b in resp.content if b.type == "tool_use"]
        text = "\n".join(b.text for b in resp.content if b.type == "text")
        stop = resp.stop_reason if resp.stop_reason in _KNOWN_STOPS else "other"
        details = getattr(resp, "stop_details", None)
        return Turn(
            stop_reason=cast(StopReason, stop),
            content=content,
            tool_calls=calls,
            text=text,
            usage=billed_usage(resp.usage),
            model=resp.model,
            request_id=resp._request_id,
            refusal_category=getattr(details, "category", None) if details else None,
        )

    def timeout_worst_case(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Usage:
        """The usage a timed-out call is charged: the reservation's input bound as cache writes (the dearest input
        rate) and the full max_tokens as output, times the attempts the SDK made (its retries included)."""
        counted = self._counted.get(_messages_key(messages))
        if counted is None:
            try:
                counted = self.count_input_tokens(system=system, tools=tools, messages=messages)
            except Exception:  # an outage, most likely: the reservation's own fallback estimate, per attempt
                counted = self.per_call_input(local_estimate(system, tools, messages))
        attempts = 1 + max(0, int(getattr(self.client, "max_retries", 0) or 0))
        bound = math.ceil(counted * COUNT_MARGIN) + COUNT_SLACK_TOKENS
        return Usage(cache_write_tokens=bound * attempts, output_tokens=self.max_tokens * attempts)

    def _timed_out(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        return Turn(
            stop_reason="other",
            content=[{"type": "text", "text": TIMEOUT_TEXT}],
            text=TIMEOUT_TEXT,
            usage=self.timeout_worst_case(system=system, tools=tools, messages=messages),
            model=self.model,
        )
