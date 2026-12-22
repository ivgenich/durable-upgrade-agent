"""Errors that say something about the PR's repo or the operator's setup, not about a bug in ddra: each has a reason
code of its own (core/reasons.py) instead of `internal_error:<type>`, with a next step for the person who reads it.

Only the reason differs. The run still ends FAILED (or NEEDS_HUMAN once a commit may exist: run_endings.py) with the
same steps in the same order, so a run recorded before these codes existed replays as it was.
"""

from ddra.core.reasons import Reason
from ddra.github.checkout import CheckoutError
from ddra.github.errors import MovedError, RequestRejectedError, ResponseTooLargeError
from ddra.sandbox.docker_runner import SandboxInfraError

_REASONS: tuple[tuple[type[Exception], Reason], ...] = (
    (CheckoutError, Reason.CHECKOUT_REFUSED),
    (ResponseTooLargeError, Reason.CHECKOUT_REFUSED),  # only the repo's tarball is downloaded with a size limit
    (MovedError, Reason.REPO_MOVED),  # a RequestRejectedError too, so it stands before it
    (RequestRejectedError, Reason.GITHUB_REFUSED),
    (SandboxInfraError, Reason.SANDBOX_FAILED),  # Docker answered but could not run it; Docker down is an outage
)


def reason_for(exc: Exception) -> Reason | None:
    return next((reason for kind, reason in _REASONS if isinstance(exc, kind)), None)
