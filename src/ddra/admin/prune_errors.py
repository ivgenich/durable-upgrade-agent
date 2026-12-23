"""What `ddra-admin prune` says was and was not deleted when it stops on an error (admin/cli.py).

`deletes` is true only with --apply and --export-audit: then DBOS workflows, audit and evidence rows go. With
--apply alone only processed webhook_inbox rows and trace files go, and a dry run deletes nothing. Order per batch
(admin/run_delete.py): per run, its DBOS workflow trees are written one at a time, read again and deleted; then our
rows go in one transaction that writes them to the file first.
"""

_AGAIN = " Run prune again to finish; it writes those again."


def after_write_failure() -> str:
    """An export write failed (only possible with --apply and --export-audit)."""
    return (
        "nothing written by the failed write was deleted. Rows written before it are in the export file and"
        " deleted, except the audit and evidence rows of the same batch (their delete rolled back) and the DBOS"
        " workflows of the run it was on or of a run held back: those are still in the database." + _AGAIN
    )


def after_dbos_error(*, apply: bool, deletes: bool) -> str:
    """DBOS's client failed: while planning, reading, exporting or deleting a run's workflows."""
    if not apply:
        return "dry run: nothing was deleted."
    if not deletes:
        return "nothing in the database was deleted; some trace files may be. Run prune again."
    return (
        "nothing of the run it was on was deleted, nor our rows of its batch. Runs before it in the batch, and"
        " earlier batches, are in the export file and their DBOS workflows are deleted (unless the run was held"
        " back); some of that run's workflows may be in the file too." + _AGAIN
    )


def after_database_error(*, apply: bool, deletes: bool) -> str:
    """Our own database failed; the transaction it was in rolled back."""
    if not apply:
        return "dry run: nothing was deleted."
    if not deletes:
        return "only processed webhook_inbox rows and trace files may have been deleted. Run prune again."
    return (
        "the transaction it was in rolled back. The DBOS workflows of its batch may already be deleted; they are"
        " in the export file. Rows of earlier batches are in the file and deleted. Rows still in the database are"
        " written again by the next prune. Run prune again to finish."
    )
