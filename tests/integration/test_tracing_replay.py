"""Step spans and verification evidence from a real whole-PR run (fake sandbox, no Docker), killed in its approval
wait and resumed: completed steps are not traced twice, spans carry no content, evidence is kept and audited."""

import json
from collections import Counter
from pathlib import Path

import pytest

from ddra.core.tracing import read_spans, span_file
from ddra.storage import evidence
from ddra.storage.db import Conn
from tests.faults.conftest import fake_url as fake_url
from tests.faults.humans import Maintainer
from tests.integration import upgrade_worker as w

pytestmark = pytest.mark.integration
VERSION = "ddra-test-trace"


def test_a_resumed_run_traces_each_completed_step_once(conn: Conn, fake_url: str, tmp_path: Path) -> None:
    run_id, pr = w.seed_run(conn, fake_url)
    work = tmp_path / "runs"
    path = span_file(work / "traces", run_id)
    first = w.spawn(conn, fake_url, run_id, work, VERSION, "first")
    w.kill_while_awaiting_approval(conn, run_id, first, work, "first")
    before = read_spans(path)
    names = {s["name"] for s in before}
    assert {"load_pr_step", "checkout_step", "model_turn_step", "verify_check_step", "gates_step"} <= names
    assert {"post_proposal_step", "decision_step"} <= names

    second = w.spawn(conn, fake_url, run_id, work, VERSION, "second")
    result = json.loads(w.finish(second, Maintainer(fake_url, w.PR), pr["head"], work, "second"))
    assert result["state"] == "APPROVED_AWAITING_HUMAN_MERGE", result
    after = read_spans(path)

    assert after[: len(before)] == before  # append-only
    keys = Counter((s["workflow_id"], s["function_id"]) for s in after)
    again = [k for k, n in keys.items() if n > 1]
    # Only a poll in flight at the kill may run again (its body ran, its output was not recorded): at most one.
    assert len(again) <= 1, again
    assert all(s["name"] == "decision_step" for s in after if (s["workflow_id"], s["function_id"]) in again)
    replayed = {(s["workflow_id"], s["function_id"]) for s in before} & {
        (s["workflow_id"], s["function_id"]) for s in after[len(before) :]
    }
    assert replayed <= set(again)
    assert {"publish_step", "ci_step", "review_step"} <= {s["name"] for s in after[len(before) :]}
    assert len({s["span_id"] for s in after}) == len(after)
    assert all(s["run_id"] == run_id and s["outcome"] == "ok" for s in after)
    assert all(s["end"] >= s["start"] and s["duration_s"] >= 0 for s in after)

    turns = [s for s in after if s["name"] == "model_turn_step"]
    assert len(turns) == 4  # the scripted model's four turns, paid once each
    assert all(t["attrs"]["output_tokens"] >= 0 and "usd" in t["attrs"] for t in turns)
    text = path.read_text()
    assert "oldFormat" not in text  # no file contents, test output or prompts
    assert "fmt.format" not in text


def test_verification_evidence_is_kept_and_audited(conn: Conn, fake_url: str, tmp_path: Path) -> None:
    run_id, _ = w.seed_run(conn, fake_url)
    work = tmp_path / "runs"
    proc = w.spawn(conn, fake_url, run_id, work, VERSION, "run")
    w.kill_while_awaiting_approval(conn, run_id, proc, work, "run")
    found = {(e.kind, e.label): e for e in evidence.for_run(conn, run_id)}
    conn.commit()
    assert set(found) == {
        ("check_output", "base"),
        ("check_output", "head"),
        ("check_output", "patched"),
        ("patch", "patch"),
        ("gate_findings", "gates"),
        ("edge_inputs", "release_notes"),
    }
    exits = [found["check_output", label].content["exit_code"] for label in ("base", "head", "patched")]
    assert exits == [0, 1, 0]
    assert "output_tail" not in found["check_output", "head"].content  # its sha256 only
    assert list(found["patch", "patch"].content["files"]) == ["src/greet.js"]
    assert found["gate_findings", "gates"].content["findings"] == []
    edge = found["edge_inputs", "release_notes"].content  # the sandbox is faked: no node_modules snapshot to read
    assert (edge["state"], edge["cases"]) == ("INCONCLUSIVE", [])  # a lost snapshot fails closed
    assert edge["reason"] == "the round's dependency snapshot is gone, so the notes were not read"
    audit = conn.execute(
        "SELECT data->>'kind', data->>'sha256' FROM audit_events WHERE run_id = %s AND kind = %s",
        (run_id, evidence.AUDIT_KIND),
    ).fetchall()
    conn.commit()
    assert sorted(audit) == sorted((e.kind, e.sha256) for e in found.values())
