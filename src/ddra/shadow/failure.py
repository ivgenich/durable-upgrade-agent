"""How a failed shadow repair is written down, and whether the night goes on after it.

Every exception from an attempt (BaseException aside: a cancelled job) ends in a ledger row, so its spend is in
spent_today and a same-day re-run cannot pay for the case again. The night goes on after a failure that belongs to
one case: a build or git error, a sandbox error, an API error about this request. It stops, after writing the row,
when the next case would fail the same way: the key or account is refused, the model is not found or not priced,
or the error is one this code does not expect.
"""

import re

import anthropic

from ddra.agent.pricing import UnpricedModelError
from ddra.bench.real import git_fetch
from ddra.bench.real.build import OutOfScopeError
from ddra.sandbox.npm_check_script import plain

MAX_STATE = 300
# One case's failure: the night goes on.
CASE_ERRORS: tuple[type[BaseException], ...] = (
    OutOfScopeError,
    git_fetch.GitError,
    RuntimeError,
    OSError,
    ValueError,
    anthropic.APIError,
)
# The next case would fail the same way: the night stops after the row is written.
NIGHT_ERRORS: tuple[type[BaseException], ...] = (
    anthropic.AuthenticationError,
    anthropic.PermissionDeniedError,
    anthropic.NotFoundError,
    anthropic.PaymentRequiredError,
    UnpricedModelError,
)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
# npm's usage text and notices: no detail about the failure. "npm error" alone is a blank line of npm's.
_NOISE = re.compile(
    r"^npm (?:error|notice)\s*$|^npm notice |^npm error\s+(?:\[|-|Usage:|Options:|aliases:|npm ci\b|"
    r"Clean install a project|Run \"npm help|A complete log of this run)"
)


def stops_night(exc: Exception) -> bool:
    return isinstance(exc, NIGHT_ERRORS) or not isinstance(exc, CASE_ERRORS)


def error_state(exc: Exception) -> str:
    return clean(f"ERROR: {type(exc).__name__}: {exc}")[:MAX_STATE]


def install_state(prefix: str, exc: Exception) -> str:
    """`prefix: <the end of the install output>`, at most MAX_STATE characters. npm prints its error last, so the
    end is kept, without the usage text and notices npm prints after some errors (`npm ci` out of sync with its
    lockfile ends with its whole option list); colour codes and control characters are dropped."""
    output = getattr(exc, "output", "") or str(exc).split("install failed:", 1)[-1]
    lines = [line for line in plain(output).splitlines() if not _NOISE.search(line)]
    detail = clean("\n".join(lines)).strip()
    room = MAX_STATE - len(prefix) - 2
    if room <= 0:
        return prefix[:MAX_STATE]
    if len(detail) > room:
        tail = detail[-room:]
        detail = tail.split(" | ", 1)[1] if " | " in tail else tail  # start at a whole line when one fits
    return f"{prefix}: {detail}"


def clean(text: str) -> str:
    """Without terminal codes (npm_check_script.plain) and C0 control characters; newlines become " | "."""
    return _CONTROL.sub("", plain(text).replace("\r\n", "\n").replace("\n", " | ").replace("\t", " "))
