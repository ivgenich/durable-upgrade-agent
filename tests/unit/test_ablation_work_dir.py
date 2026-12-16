"""RB-02: the ablation re-checks build the real cases under DDRA_WORK_DIR, never inside the checkout's `.cache`."""

from pathlib import Path
from typing import Any

import pytest

from ddra.bench.ablation import recheck, today
from ddra.bench.ablation.datasets import BY_NAME
from ddra.bench.records import load_dir

REPO = Path(__file__).resolve().parents[2]


class _NoBuildError(Exception):
    pass


def _spy(seen: list[Path | None]) -> Any:
    def load_entry(entry: object, *, root: Path | None = None, **_: object) -> object:
        seen.append(root)
        raise _NoBuildError

    return load_entry


def test_recheck_builds_real_cases_under_the_work_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DDRA_WORK_DIR", str(tmp_path))
    seen: list[Path | None] = []
    monkeypatch.setattr(recheck, "load_entry", _spy(seen))
    ds = BY_NAME["real-sonnet-5-5-run1"]
    rec = next(r for r in load_dir(REPO / ds.folder) if r.case_id == "harvard-lil__js-wacz__41")
    with pytest.raises(recheck.NotEvaluableError, match="not built locally"):
        recheck.record_current(REPO, ds, "x.json", rec, {})
    assert seen == [tmp_path / "real"]


def test_human_fixes_build_real_cases_under_the_work_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DDRA_WORK_DIR", str(tmp_path))
    seen: list[Path | None] = []
    monkeypatch.setattr(today, "load_entry", _spy(seen))
    with pytest.raises(today.CasesNotBuiltError):
        today.human_codes(REPO)
    assert seen == [tmp_path / "real"]
