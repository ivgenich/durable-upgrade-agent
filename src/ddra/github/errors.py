"""Typed outcomes of talking to GitHub. 'Unclear' errors mean the write may or may not have happened."""


class GitHubError(Exception):
    pass


class UnclearResponseError(GitHubError):
    """Timeout, dropped connection, 5xx or an HTML 400 after the request was sent: the write may have happened."""


class RateLimitedError(GitHubError):
    """Primary or secondary rate limit: nothing was done, try again after `retry_after_s`."""

    def __init__(self, retry_after_s: float) -> None:
        # Only the number goes into args: pickling (DBOS records step errors) re-calls __init__(*args),
        # so a formatted message in args would be wrapped a second time on replay.
        super().__init__(retry_after_s)
        self.retry_after_s = retry_after_s

    def __str__(self) -> str:
        return f"rate limited, retry after {self.retry_after_s}s"


class RequestRejectedError(GitHubError):
    """A definite 4xx: nothing was written."""


class MovedError(RequestRejectedError):
    """A 3xx: GitHub moved what was asked for (a renamed or transferred repo answers its old name with 301, or 307
    for a write). The client never follows it, so nothing was read or written."""


class ResponseTooLargeError(GitHubError):
    """A download went over its byte cap: not transient, retrying gets the same size."""
