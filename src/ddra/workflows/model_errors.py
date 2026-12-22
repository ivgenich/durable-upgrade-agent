"""Each failed model call, counted for /metrics (core/outside_calls.py). A retry that fails counts again."""

import anthropic

from ddra.agent.provider import TIMEOUT_TEXT, Turn
from ddra.core.outside_calls import MODEL


def kind(exc: anthropic.APIError) -> str:
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return "auth"
    if isinstance(exc, anthropic.RateLimitError):
        return "rate_limit"
    if isinstance(exc, anthropic.InternalServerError):
        return "server"
    return "network" if isinstance(exc, anthropic.APIConnectionError) else "other"


def failed(exc: anthropic.APIError) -> None:
    MODEL.failed(kind(exc))


def note(turn: Turn) -> None:
    """The provider gives a call that timed out back as a turn, not as an error."""
    if turn.text == TIMEOUT_TEXT:
        MODEL.failed("network")
