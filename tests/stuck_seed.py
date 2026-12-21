"""Seed DBOS's real tables with runs shaped as the service makes them, for report.stuck_runs tests and timings.

The dbos schema comes from DBOS's own migrations, so its indexes are the ones a real service database has. Each
run has a pr_run workflow with step rows; step 7 starts its repair round `<run id>-7` and step 8 waits for it (both
rows name the child, as DBOS records them). Some runs also have a successor link (another run id) and a notice
workflow (`<run id>:notice:0`): neither counts for the run.
"""

import sqlalchemy as sa
from dbos._migration import ensure_dbos_schema, run_dbos_migrations

from ddra.storage.db import Conn

NOW_MS = "(EXTRACT(EPOCH FROM now()) * 1000)::bigint"


def dbos_schema(url: str) -> None:
    engine = sa.create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))
    try:
        ensure_dbos_schema(engine, "dbos")
        run_dbos_migrations(engine, "dbos", use_listen_notify=False)
    finally:
        engine.dispose()


def seed(conn: Conn, runs: int, steps_per_run: int, active: int) -> None:
    """`runs` runs (the first `active` not finished, the rest ended), each with `steps_per_run` parent steps plus
    the round's own two steps. Active run n's newest step is n x 20 minutes old, in the parent (n odd) or in the
    round (n even): runs 6 and up are stuck at the 2 h limit, and for runs 2 and 4 only the round's step says they
    are not. All SQL here is fixed text: no value is formatted into it."""
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state, terminal, updated_at)"
        " SELECT 'ddra:v1:me/my_app:' || n || ':h' || n, 'me/my_app', n, 'h' || n, 'b',"
        "  CASE WHEN n <= %s THEN 'AWAITING_APPROVAL' ELSE 'MERGED' END, n > %s, now() - interval '30 days'"
        " FROM generate_series(1, %s) n",
        (active, active, runs),
    )
    run = "'ddra:v1:me/my_app:' || n || ':h' || n"
    age = f"{NOW_MS} - n::bigint * 1200000"  # n times 20 minutes ago
    old = f"{NOW_MS} - 40::bigint * 24 * 3600000"
    parent_t = f"CASE WHEN n <= %(active)s AND n %% 2 = 1 THEN {age} ELSE {old} END"
    round_t = f"CASE WHEN n <= %(active)s AND n %% 2 = 0 THEN {age} ELSE {old} END"
    child = f"CASE f WHEN 7 THEN {run} || '-7' WHEN 8 THEN {run} || '-7'"
    child += " WHEN 3 THEN 'ddra:v1:me/my_app:' || (n + 1) || ':h' || (n + 1) || ':g1' END"  # a successor
    params = {"runs": runs, "steps": steps_per_run, "active": active}
    conn.execute(
        "INSERT INTO dbos.operation_outputs (workflow_uuid, function_id, function_name, child_workflow_id,"  # noqa: S608
        "  started_at_epoch_ms, completed_at_epoch_ms)"
        f" SELECT {run}, f, 'step', {child}, {parent_t} - 1000, {parent_t}"
        " FROM generate_series(1, %(runs)s) n, generate_series(1, %(steps)s) f",
        params,
    )
    conn.execute(  # the round's own steps
        "INSERT INTO dbos.operation_outputs (workflow_uuid, function_id, function_name, started_at_epoch_ms,"  # noqa: S608
        "  completed_at_epoch_ms)"
        f" SELECT {run} || '-7', f, 'step', {round_t} - 1000, {round_t}"
        " FROM generate_series(1, %(runs)s) n, generate_series(1, 2) f",
        params,
    )
    conn.execute(  # a recent step of the successor and of a notice: neither may count for run n
        "INSERT INTO dbos.operation_outputs (workflow_uuid, function_id, function_name, completed_at_epoch_ms)"  # noqa: S608
        f" SELECT 'ddra:v1:me/my_app:' || (n + 1) || ':h' || (n + 1) || ':g1', 1, 'step', {NOW_MS}"
        " FROM generate_series(1, %(active)s) n"
        f" UNION ALL SELECT {run} || ':notice:0', 1, 'step', {NOW_MS} FROM generate_series(1, %(active)s) n",
        params,
    )
    conn.execute(
        "INSERT INTO dbos.workflow_status (workflow_uuid, status, name, created_at, updated_at)"  # noqa: S608
        f" SELECT {run}, 'PENDING', 'pr_run', {old}, {old} FROM generate_series(1, %(runs)s) n",
        params,
    )
    conn.execute("ANALYZE")
    conn.commit()
