"""find_removed_commit's answers to odd activity-log replies (V1-01), without a fake server."""

from typing import Any

import pytest

from ddra.github.commits import find_removed_commit
from ddra.github.errors import RequestRejectedError


class _Gh:
    def __init__(self, activity: Any, commit_error: str | None = None) -> None:
        self.activity, self.commit_error = activity, commit_error

    def get(self, path: str, **_: Any) -> Any:
        if path.endswith("/activity"):
            return self.activity
        raise RequestRejectedError(f"GET {path}: HTTP {self.commit_error}")


@pytest.mark.parametrize("body", [{"message": "x"}, None, "text"])
def test_a_log_that_is_not_a_list_is_unreadable(body: Any) -> None:
    with pytest.raises(RequestRejectedError, match="expected a list"):
        find_removed_commit(_Gh(body), "o/r", "b", "p" * 40, "k")  # type: ignore[arg-type]


@pytest.mark.parametrize("status", ["404 Not Found", "422 No commit found for SHA"])
def test_a_gone_before_commit_is_not_ours(status: str) -> None:
    gh = _Gh([{"before": "a" * 40}], status)
    assert find_removed_commit(gh, "o/r", "b", "p" * 40, "k") is None  # type: ignore[arg-type]


def test_another_rejection_still_stops() -> None:
    gh = _Gh([{"before": "a" * 40}], "403 Forbidden")
    with pytest.raises(RequestRejectedError):
        find_removed_commit(gh, "o/r", "b", "p" * 40, "k")  # type: ignore[arg-type]
