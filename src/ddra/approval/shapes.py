"""RA-05: the decision read checks the shape of GitHub's answers. A 200 of the wrong JSON shape (a proxy or an
incident page that serves JSON) raises UnclearResponseError, like a 200 that is not JSON (github.client), so the
caller retries within its existing caps instead of ending the run FAILED or calling the proposal missing."""

from typing import Any

from ddra.github.errors import UnclearResponseError


def pull_head(pull: Any, where: str) -> str:
    """The PR head sha from a GET /pulls/N answer."""
    head = pull.get("head") if isinstance(pull, dict) else None
    sha = head.get("sha") if isinstance(head, dict) else None
    if not isinstance(sha, str) or not sha:
        raise UnclearResponseError(f"GET {where}: the answer has no head sha")
    return sha


def comments(items: list[Any], where: str) -> list[dict[str, Any]]:
    """Issue comments, each an object with an integer id."""
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), int) or isinstance(item.get("id"), bool):
            raise UnclearResponseError(f"GET {where}: a comment of the wrong shape")
        if item.get("user") is not None and not isinstance(item.get("user"), dict):  # V-H4
            raise UnclearResponseError(f"GET {where}: a comment whose user is not an object")
    return items
