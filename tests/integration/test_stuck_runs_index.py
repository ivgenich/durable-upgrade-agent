"""report.stuck_runs reads DBOS's step rows through DBOS's primary key, and finds the same stuck runs as the
definition: a step of the run's workflow, or of any workflow whose id starts with `<run id>-`.

The old query tested that prefix with starts_with, which no index serves: it read all of dbos.operation_outputs
once per active run, and the alert pass's 25 s statement limit turned a large table into a false db:timeout.
"""

import json

import pytest

from ddra.mac import report
from ddra.storage.db import Conn
from tests.helpers import db_url
from tests.stuck_seed import dbos_schema, seed

pytestmark = pytest.mark.integration

# The definition the rewrite must agree with: the query report.stuck_runs used before.
REFERENCE = """
SELECT run_id, state, idle FROM (SELECT r.run_id, r.state, EXTRACT(EPOCH FROM now() - greatest(r.updated_at,
  to_timestamp((SELECT max(coalesce(o.completed_at_epoch_ms, o.started_at_epoch_ms)) FROM dbos.operation_outputs o
    WHERE o.workflow_uuid = r.run_id OR starts_with(o.workflow_uuid, r.run_id || '-')) / 1000.0),
  to_timestamp((SELECT w.updated_at FROM dbos.workflow_status w WHERE w.workflow_uuid = r.run_id) / 1000.0))) AS idle
 FROM repair_runs r WHERE NOT r.terminal AND NOT r.waiting) t WHERE idle > %s ORDER BY idle DESC
"""


@pytest.fixture
def seeded(conn: Conn) -> Conn:
    dbos_schema(db_url(conn))
    seed(conn, runs=5000, steps_per_run=8, active=20)
    return conn


def test_the_same_runs_are_stuck_as_by_the_prefix_definition(seeded: Conn) -> None:
    """Both in one transaction, so now() is the same and the idle times match to the digit."""
    got = report.stuck_runs(seeded)
    want = [
        (str(r), str(s), float(str(i))) for r, s, i in seeded.execute(REFERENCE, (report.STUCK_AFTER_S,)).fetchall()
    ]
    seeded.commit()
    assert [(s.run_id, s.state, s.idle_s) for s in got] == want
    stuck = {s.run_id for s in got}
    assert stuck == {f"ddra:v1:me/my_app:{n}:h{n}" for n in range(6, 21)}  # runs 1-5 have a step under 2 h old


def _scans(plan: object) -> list[tuple[str, str]]:
    """(node type, relation) of every node in an EXPLAIN (FORMAT JSON) plan."""
    out: list[tuple[str, str]] = []
    if isinstance(plan, dict):
        if "Relation Name" in plan:
            out.append((str(plan["Node Type"]), str(plan["Relation Name"])))
        for value in plan.values():
            out += _scans(value)
    elif isinstance(plan, list):
        for item in plan:
            out += _scans(item)
    return out


def test_the_step_rows_are_read_through_an_index(seeded: Conn) -> None:
    row = seeded.execute("EXPLAIN (FORMAT JSON) " + report.STUCK_DBOS_SQL, (report.STUCK_AFTER_S,)).fetchone()
    seeded.commit()
    assert row is not None
    plan = row[0] if isinstance(row[0], list) else json.loads(str(row[0]))
    steps = [node for node, table in _scans(plan) if table == "operation_outputs"]
    assert steps, plan
    assert "Seq Scan" not in steps, steps  # an index scan, or a bitmap heap scan over an index
