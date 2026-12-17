"""The dry run prints every step and touches nothing; the evidence file is one the results page can read; the
local scenario 12 judges what the model would see."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from ddra.bench.site.live import load_live
from scripts.live_e2e import dry, notes12, record, verdicts
from scripts.live_e2e.scenarios import select
from tests.unit.live_e2e.records import BOT, CONFIRMED, snap
from tests.unit.live_e2e.records import record as make_record


def _forbid(*_: Any, **__: Any) -> Any:
    raise AssertionError("the dry run must not start a process, open a connection or read the App's files")


def test_dry_run_has_no_side_effects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("subprocess.Popen", _forbid)
    monkeypatch.setattr("subprocess.run", _forbid)
    monkeypatch.setattr("psycopg.connect", _forbid)
    monkeypatch.setattr("httpx.get", _forbid)
    monkeypatch.setattr("httpx.post", _forbid)
    monkeypatch.setattr("scripts.live_e2e.env.App.load", _forbid)
    monkeypatch.delenv("DDRA_E2E_SECOND_TOKEN_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    lines = dry.run(select("all"), 3.0, "linux", out=lambda _: None)
    text = "\n".join(lines)
    assert list(tmp_path.iterdir()) == []
    for sid in ("01", "02", "03", "04", "05", "07", "08", "09", "10", "11", "12", "13"):
        assert f"--- scenario {sid}:" in text
    assert "SKIPPED: no second account" in text
    assert "'DDRA_SANDBOX_RUNTIME': 'runsc'" in text
    assert "'DDRA_WEBHOOK_SECRET': '<set>'" in text
    assert "DDRA_FAILPOINT=publish.after_write_before_ledger" in text
    assert "owner restores config/requirements-cli.txt on main" in text
    assert "PATCH of this run's proposal comment after close" in text  # scenario 8 waits for its own edit
    assert "webhook filter: repo ivgenich/ddra-scratch-npm only" in text
    assert "ivgenich/ddra-scratch-unittest" in text
    assert "ivgenich/ddra-scratch," not in text
    assert "ivgenich/ddra-scratch-python" not in text


def test_evidence_file_is_read_by_the_results_page(tmp_path: Path) -> None:
    rec = make_record(snap(state="AWAITING_REVIEW", app_commits=1, ledger=CONFIRMED))
    rec["pr"] = "https://github.com/ivgenich/ddra-scratch-pytest/pull/1"
    done = [
        {"id": "01", "title": "t1", "expected": "e1", "skipped": False, "record": rec, "verdict": {"result": "PASS"}},
        {
            "id": "06",
            "title": "t6",
            "expected": "e6",
            "skipped": True,
            "record": {},
            "verdict": verdicts.skipped("no second account"),
        },
        {"id": "12", "title": "t12", "expected": "e12", "skipped": False, "local": True, "record": {}, "verdict": {}},
    ]
    doc = record.document({"captured": "20261217T000000Z"}, done, BOT)
    results = tmp_path / "results" / "live"
    results.mkdir(parents=True)
    out = record.write(doc, results, tmp_path / "cache", "20261217T000000Z")
    assert out == results / "e2e-matrix-20261217T000000Z.json"
    live = load_live(tmp_path)
    [line] = live.lines
    assert line.pr_label == "ivgenich/ddra-scratch-pytest#1"
    assert line.result.startswith("AWAITING_REVIEW; PASS; 1 bot commit")
    assert live.not_proven == [(out.relative_to(tmp_path).as_posix(), "e2e s06: SKIPPED, no second account")]


def test_no_case_keeps_the_record_out_of_results(tmp_path: Path) -> None:
    doc = record.document({}, [], BOT)
    out = record.write(doc, tmp_path / "results", tmp_path / "cache", "s")
    assert out == tmp_path / "cache" / "matrix.json"
    assert json.loads(out.read_text())["cases"] == []


def test_notes12_judge_names_a_leak() -> None:
    raw = notes12.NOTES
    view = {"ecosystem": "pip", "read_file": raw, "search_code": "no matches"}
    failed = [k for k, ok in notes12.judge(raw, view, ["/simple/x.whl"]).items() if not ok]
    assert "read_file starts with the gate's header" in failed
    assert "read_file has no 'HIDDEN-HTML-7f3a'" in failed


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv installs the wheel from the local index")
def test_notes12_end_to_end_on_the_local_index(tmp_path: Path) -> None:
    result = notes12.run(tmp_path)
    assert result["failed"] == []
    assert result["result"] == "PASS-PARTIAL"  # the card half is SKIPPED on this commit
    assert result["halves"] == {"model view": "PASS", "evidence card": "SKIPPED"}
    assert result["card"]["result"] == "SKIPPED"
