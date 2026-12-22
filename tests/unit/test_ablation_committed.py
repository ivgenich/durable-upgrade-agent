"""The ablation over the committed records: production reproduces every record, and the results files are current."""

import argparse
import shutil
from pathlib import Path

import pytest

from ddra.bench.ablation import cli, report
from ddra.bench.ablation.configs import BY_ID, C0
from ddra.bench.ablation.datasets import DATASETS, Dataset
from ddra.bench.ablation.items import case_kinds, load
from ddra.bench.ablation.regrade import mismatches

ROOT = Path(__file__).parents[2]
HEADER = ROOT / "results" / "ablation" / "ablation-v1.json"


@pytest.mark.parametrize("ds", DATASETS, ids=[d.name for d in DATASETS])
def test_production_reproduces_every_committed_record(ds: Dataset) -> None:
    if not (ROOT / ds.folder).is_dir():
        pytest.skip(f"{ds.folder} not committed yet")
    assert mismatches(load(ROOT, ds, case_kinds(ROOT)).items, BY_ID[C0]) == []


def test_the_committed_ablation_is_current(capsys: pytest.CaptureFixture[str]) -> None:
    if not HEADER.is_file():
        pytest.skip("results/ablation/ablation-v1.json not written yet")
    assert cli.main(argparse.Namespace(root=ROOT, out=None, check=HEADER)) == 0
    assert "results/ablation/today-gates.json is not checked" in capsys.readouterr().out


def _small_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    names = ("real-sonnet-5-5-run1", "real-reference-run3")
    for name in names:
        shutil.copytree(ROOT / "results" / name, tmp_path / "results" / name)
    (tmp_path / "benchmarks").mkdir()
    monkeypatch.setattr(report, "DATASETS", tuple(d for d in DATASETS if d.name in names))
    monkeypatch.setattr(report, "GROUPS", ())
    return tmp_path


def test_write_then_check_then_detect_a_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _small_root(tmp_path, monkeypatch)
    header = root / "out" / "abl.json"
    assert cli.main(argparse.Namespace(root=root, out=header, check=None)) == 0
    assert {p.name for p in header.parent.iterdir()} == {"abl.json", "abl.results.jsonl", "abl.records.jsonl"}
    assert cli.main(argparse.Namespace(root=root, out=None, check=header)) == 0
    part = header.with_name("abl.records.jsonl")
    part.write_text(part.read_text() + " ", encoding="utf-8")
    assert cli.main(argparse.Namespace(root=root, out=None, check=header)) == 1


def test_a_record_production_cannot_reproduce_stops_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _small_root(tmp_path, monkeypatch)
    record = sorted((root / "results" / "real-reference-run3").glob("*.json"))[0]
    text = record.read_text()
    flipped = text.replace('"gates_passed": false', '"gates_passed": true', 1)
    if flipped == text:
        flipped = text.replace('"gates_passed": true', '"gates_passed": false', 1)
    record.write_text(flipped)
    header = root / "out" / "abl.json"
    assert cli.main(argparse.Namespace(root=root, out=header, check=None)) == 2
    assert not header.exists()
