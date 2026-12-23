"""Which model API errors concern the operator's account or setup, not the request: the key, the credit, a spend
limit, or the model id. Every other run meets the same refusal, so the round ends `model_refused`
(durable_retry.ModelRefusedError) instead of `internal_error:<type>`.

What the API sends (platform.claude.com/docs/en/api/errors and /api/rate-limits, read on 23 Dec 2026):

- 401: the key is malformed, revoked or expired. 402 `billing_error`: a payment problem.
- 403 `permission_error` and 404 `not_found_error`: the key may not use the model, or the model id is unknown or
  retired. The service calls one fixed path and names no other resource, so a 404 of this type is about the model.
  A 403 or 404 without the API's error type came from something in between, which may object to one request's
  content: it stays as it was.
- 429 with the code `enforced_spend_limit_reached` or `contract_spend_limit_reached`: a spend cap, which holds until
  the next month or a higher limit. A 429 without such a code is a rate limit and is waited out.
- 400 `invalid_request_error`: used for bad requests, and also for no credit, a spend limit the operator set, a
  disabled organization and a model that needs data retention. Some of these have an error code. The others have
  only their text. The docs advise against matching text, but there is nothing else to tell them from a prompt that is
  too long. So only the known openings are matched, at the start of the message. If the API changes one, the run ends
  `internal_error:BadRequestError`, as before.

The message is read here and goes no further: only the error's type name leaves this module's callers.
"""

import anthropic

_ACCOUNT_CODES = frozenset(
    {
        "enforced_spend_limit_reached",
        "contract_spend_limit_reached",
        "organization_on_hold",
        "cmek_key_disabled",
        "cmek_key_network_blocked",
        "inference_geo_required",
    }
)
_ACCOUNT_OPENINGS = (
    "your credit balance is too low",
    "you have reached your specified api usage limits",
    "you have reached your specified workspace api usage limits",
    "this organization has been disabled",
    "in order to access this model, your organization or workspace must have data retention enabled",
)


def concerns_account(exc: BaseException) -> bool:
    if not isinstance(exc, anthropic.APIStatusError) or isinstance(exc, anthropic.InternalServerError):
        return False
    kind = getattr(exc, "type", None)  # None when the body is not the API's, or on an older SDK
    if exc.status_code in (401, 402) or kind == "billing_error":
        return True
    if getattr(exc, "error_code", None) in _ACCOUNT_CODES:
        return True
    if exc.status_code == 403:
        return kind == "permission_error"
    if exc.status_code == 404:
        return kind == "not_found_error"
    if exc.status_code == 400:
        message = getattr(exc, "api_message", None)
        return isinstance(message, str) and message.strip().lower().startswith(_ACCOUNT_OPENINGS)
    return False
