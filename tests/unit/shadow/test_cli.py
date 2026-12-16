"""The shadow CLI: paid repair stays off by default; grade and report keep their own arguments."""

from pathlib import Path

import pytest

from ddra.bench import cli
from ddra.shadow import ledger


def test_repair_is_off_without_the_switch(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                          tmp_path: Path) -> None:  # fmt: skip
    monkeypatch.delenv("DDRA_SHADOW_PAID", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-used")
    assert cli.main(["shadow", "repair", "--ledger", str(tmp_path / "l.jsonl")]) == 0
    assert "paid repair is off" in capsys.readouterr().out
    assert not (tmp_path / "l.jsonl").exists()


def test_report_runs_through_the_bench_cli(tmp_path: Path) -> None:
    (tmp_path / ledger.LEDGER).parent.mkdir(parents=True)
    (tmp_path / ledger.LEDGER).write_text("")
    assert cli.main(["shadow", "report", "--root", str(tmp_path)]) == 0
    assert (tmp_path / "results/shadow/summary.json").is_file()
    assert cli.main(["shadow", "report", "--root", str(tmp_path), "--check"]) == 0
