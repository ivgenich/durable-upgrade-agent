"""The windows purge-repo waits for are the ones the service reads (admin/purge_rows.py), and its error texts."""

import pytest

from ddra.admin import purge_errors, purge_rows
from ddra.app import drainer
from ddra.status_check import records


def test_the_24_hours_are_the_windows_of_the_readers() -> None:
    assert purge_rows.RECENT_S >= drainer.SUCCESSOR_WINDOW_S
    assert purge_rows.RECENT_S >= records.NEW_WINDOW_S


@pytest.mark.parametrize("apply", [False, True])
def test_an_error_says_whether_anything_may_be_gone(apply: bool) -> None:
    said = purge_errors.after_error(apply=apply)
    assert ("nothing was deleted" in said) is not apply
    assert ("Run purge-repo again" in said) is apply
