"""admin/prune_errors.py: what prune says was deleted when it stops, by mode."""

from collections.abc import Callable

import pytest

from ddra.admin import prune_errors


@pytest.mark.parametrize("say", [prune_errors.after_dbos_error, prune_errors.after_database_error])
def test_a_dry_run_never_claims_anything_went(say: Callable[..., str]) -> None:
    for deletes in (False, True):
        assert say(apply=False, deletes=deletes) == "dry run: nothing was deleted."


def test_apply_without_an_export_names_only_the_inbox_and_trace_files() -> None:
    said = prune_errors.after_dbos_error(apply=True, deletes=False)
    assert said == "nothing in the database was deleted; some trace files may be. Run prune again."
    assert "export file" not in prune_errors.after_database_error(apply=True, deletes=False)
    assert "webhook_inbox" in prune_errors.after_database_error(apply=True, deletes=False)


def test_with_an_export_the_file_is_named() -> None:
    assert "export file" in prune_errors.after_dbos_error(apply=True, deletes=True)
    assert "export file" in prune_errors.after_database_error(apply=True, deletes=True)
    assert "of the run it was on or of a run held back" in prune_errors.after_write_failure()
