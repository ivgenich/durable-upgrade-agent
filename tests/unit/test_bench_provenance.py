"""New run records say which code and which gates produced them; older records still load."""

import argparse
from pathlib import Path

import pytest

from ddra.bench import provenance, run_cli
from ddra.bench.records import load_dir
from ddra.bench.run import GATES
from tests.unit.test_bench_records import make_record

ROOT = Path(__file__).resolve().parents[2]


def test_old_records_load_without_the_new_fields() -> None:
    record = make_record()
    assert (record.code_version, record.gates, record.source) == (None, None, None)


def test_new_fields_round_trip(tmp_path: Path) -> None:
    record = make_record(code_version="git:abc123", gates=list(GATES), source="spike-transcription")
    (tmp_path / "r.json").write_text(record.model_dump_json())
    assert load_dir(tmp_path) == [record]


def test_committed_runs_are_labelled_spike_transcriptions() -> None:
    records = load_dir(ROOT / "results" / "runs")
    assert records
    assert {r.source for r in records} == {"spike-transcription"}


def test_content_hash_tracks_security_and_bench_code(tmp_path: Path) -> None:
    for sub in provenance.HASHED:
        (tmp_path / sub).mkdir()
        (tmp_path / sub / "a.py").write_text("x = 1\n")
    before = provenance.content_hash(tmp_path)
    assert before.startswith("sha256:")
    assert provenance.content_hash(tmp_path) == before
    (tmp_path / "security" / "a.py").write_text("x = 2\n")
    assert provenance.content_hash(tmp_path) != before


def test_code_version_is_git_or_hash() -> None:
    assert provenance.code_version().startswith(("git:", "sha256:"))


def test_run_defaults_out_to_the_work_dir_not_results(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DDRA_WORK_DIR", str(tmp_path))
    out = run_cli.default_out()
    assert out.parent == tmp_path / "bench-runs"
    parser = argparse.ArgumentParser()
    run_cli.add_parser(parser.add_subparsers(dest="command"))
    assert parser.parse_args(["run"]).out is None  # resolved to default_out() at run time
