"""What `ddra-admin purge-repo` says was and was not deleted when it stops on an error (admin/cli.py).

The order per batch is prune's (admin/run_delete.py): each run's DBOS workflows, then our rows of the batch in one
transaction, then the trace files; the deliveries and the events with no run come last.
"""

_AGAIN = " Run purge-repo again to finish."


def after_write_failure() -> str:
    """An export write failed (only possible with --apply and --export-audit)."""
    return (
        "the purge is not finished. Nothing written by the failed write was deleted. What was written before it is in"
        " the export file, and some of it is already deleted." + _AGAIN + " It writes what is left again."
    )


def after_error(*, apply: bool) -> str:
    if not apply:
        return "dry run: nothing was deleted."
    return (
        "the purge is not finished. The transaction it was in rolled back; what earlier steps deleted stays deleted."
        + _AGAIN
    )
