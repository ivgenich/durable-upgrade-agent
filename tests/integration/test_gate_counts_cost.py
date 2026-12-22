"""What one refresh of ddra_gate_findings_total costs on a large seeded database (app/gate_counts.py)."""

import json
import re
import time
from datetime import timedelta

import pytest

from ddra.app import gate_codes
from ddra.app.gate_counts import OVERLAP, GateCounts
from ddra.storage import gate_events
from ddra.storage.db import Conn

pytestmark = pytest.mark.integration


def seed_large(conn: Conn, n_runs: int, per_run: int) -> None:
    """`n_runs` ended runs over 90 days, one a minute or so, each with `per_run` audit rows, the last a block."""
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state, terminal, created_at,"
        " updated_at) SELECT 'r' || i, 'o/r', i, 'h', 'b', 'NEEDS_HUMAN', true, t, t FROM (SELECT i,"
        " now() - i * interval '90 days' / %s AS t FROM generate_series(1, %s) i) s",
        (n_runs, n_runs),
    )
    ending = json.dumps({"to": "NEEDS_HUMAN", "reason": "long_line", "reasons": ["long_line"]})
    conn.execute(
        "INSERT INTO audit_events (run_id, kind, data, created_at) SELECT r.run_id,"
        " CASE WHEN j > %s / 2 THEN 'transition' ELSE 'evidence' END,"
        ' CASE WHEN j = %s THEN %s::jsonb ELSE \'{"to": "X"}\' END, r.updated_at'
        " FROM repair_runs r CROSS JOIN generate_series(1, %s) j",
        (per_run, per_run, ending, per_run),
    )
    conn.commit()
    conn.execute("ANALYZE repair_runs")
    conn.execute("ANALYZE audit_events")
    conn.commit()


def test_a_refresh_never_scans_the_audit_table_and_reads_only_recently_changed_runs(conn: Conn) -> None:
    seed_large(conn, 20_000, 10)
    conn.execute("SET max_parallel_workers_per_gather = 0")
    now = gate_events.now(conn)
    args = {"since": now - OVERLAP, "until": now + OVERLAP, "single": sorted(gate_codes.RULES)}
    plan = [str(r[0]) for r in conn.execute(f"EXPLAIN (ANALYZE, COSTS OFF) {gate_events.SQL}", args).fetchall()]
    audit = [line for line in plan if "on audit_events" in line]
    assert any("audit_events_run_kind" in line for line in audit), plan  # an index or a bitmap index scan
    assert not any("Seq Scan" in line for line in audit), audit
    recent = conn.execute("SELECT count(*) FROM repair_runs WHERE updated_at >= %s", (now - OVERLAP,)).fetchone()
    assert recent is not None
    assert 0 < int(str(recent[0])) < 10  # of 20,000
    loops = {int(m[1]) for line in audit if (m := re.search(r"loops=(\d+)", line))}
    assert loops == {int(str(recent[0]))}, audit  # one lookup per recently changed run
    counts = GateCounts()
    counts.update(conn, now - timedelta(days=1))
    began = time.monotonic()
    counts.update(conn, now - timedelta(days=1))
    assert time.monotonic() - began < 1.0
