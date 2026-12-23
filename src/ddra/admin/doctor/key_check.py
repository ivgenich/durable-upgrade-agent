"""`ddra-admin doctor --check-key`: does Anthropic accept the API key and DDRA_MODEL? One request,
only when asked.

The request is a token count (POST /v1/messages/count_tokens) of one fixed word. Anthropic documents it as free, no
model answers, and the service makes the same request before each model call. Not GET /v1/models/{id}: the API
reference says a retired model stays in that list, so it would pass here and fail in a run.

What a pass does not say: that the account has credit or room under its spend limit. Only a paid call shows that.

The line holds the error's class and HTTP status, never the API's message, the key or any part of it.
"""

import anthropic

from ddra.admin.doctor.result import Line, fail, ok, warn
from ddra.agent.anthropic_provider import make_client
from ddra.core.config import Settings

CHECK = "model_key"
TIMEOUT_S = 10.0
KEY = "check ANTHROPIC_API_KEY (docs/RUNBOOK.md, Rotate the Anthropic API key), then restart the service"
CONSOLE = "look at the organization, its billing and its limits in the Anthropic console"
# HTTP status -> what to do. Only these say that the key, the account or the model is refused.
REFUSED = {
    400: f"check DDRA_MODEL, and {CONSOLE}",
    401: KEY,
    402: CONSOLE,
    403: f"the key may not use this: check its workspace in the Anthropic console; or {KEY}",
    404: "check DDRA_MODEL: the name is wrong, the model is retired, or the key's workspace has no access to it",
}
LATER = "try again later; runs wait out a short outage on their own"


def check_key(settings: Settings, *, client: anthropic.Anthropic | None = None) -> Line:
    key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else ""
    if not key:
        return fail(CHECK, "no ANTHROPIC_API_KEY: ddra-serve does not start without it", "set ANTHROPIC_API_KEY")
    if not (key.isascii() and key.isprintable()) or " " in key:
        return fail(CHECK, "ANTHROPIC_API_KEY holds a character no key has (a space or a line break?)", KEY)
    model = settings.model
    try:
        (client or make_client(api_key=key, sdk_retries=0)).messages.count_tokens(
            model=model, messages=[{"role": "user", "content": "ping"}], timeout=TIMEOUT_S
        )
    except anthropic.APIStatusError as exc:
        return _answered(exc, model)
    except Exception as exc:  # no connection, a timeout, an answer that is not the API's: the key was not judged
        return warn(CHECK, f"not checked: no usable answer from Anthropic ({type(exc).__name__})", LATER)
    return ok(CHECK, f"Anthropic accepts the key for {model} (a free token count; credit and limits are not checked)")


def _answered(exc: anthropic.APIStatusError, model: str) -> Line:
    said = f"{type(exc).__name__}, HTTP {exc.status_code}"
    if exc.type is None:  # not the API's error shape: a proxy on the way answered
        return warn(CHECK, f"not checked: something before the Anthropic API answered ({said})", "check the network")
    if exc.status_code in REFUSED:
        return fail(CHECK, f"Anthropic refused the key or the model {model} ({said})", REFUSED[exc.status_code])
    if exc.status_code == 429:
        return warn(CHECK, f"not checked: over a limit ({said})", f"try again later; if it stays, {CONSOLE}")
    return warn(CHECK, f"not checked: Anthropic could not answer ({said})", LATER)
