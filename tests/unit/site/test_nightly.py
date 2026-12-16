"""The page's Nightly section: the latest summary from the nightly-results branch, numbers from the file only."""

import json
from pathlib import Path
from typing import Any

import pytest

from ddra.bench.cli import main
from ddra.bench.site.nightly import BRANCH_URL, load_latest
from ddra.bench.site.nightly_html import section
from ddra.bench.site.sources import SiteSourceError

from .conftest import REPO


def _summary(**extra: object) -> dict[str, Any]:
    """A nightly file: the local summary's shape, as the publish job writes it."""
    data = json.loads((REPO / "results/kill-matrix-5x-local.summary.json").read_text(encoding="utf-8"))
    return dict(data) | extra


def _write(folder: Path, name: str, data: dict[str, object]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps(data), encoding="utf-8")


def test_the_latest_file_wins_by_date_then_run_id(tmp_path: Path) -> None:
    _write(tmp_path, "2026-12-15-900.json", _summary(passed=1))
    _write(tmp_path, "2026-12-16-99.json", _summary(passed=2))
    _write(tmp_path, "2026-12-16-100.json", _summary(passed=3, commit="a" * 40, job_result="success"))
    _write(tmp_path, "notes.json", _summary(passed=4))  # not a nightly name: ignored
    run = load_latest(tmp_path)
    assert (run.name, run.passed, run.nights) == ("2026-12-16-100.json", 3, 3)
    assert run.job_result == "success"
    assert run.commit == "a" * 40
    assert run.url == BRANCH_URL + "2026-12-16-100.json"


def test_numbers_on_the_page_come_from_the_file(tmp_path: Path) -> None:
    data = _summary(tests=350, passed=349, failed=1, duplicate_writes=0, job_result="failure", commit="b" * 40)
    _write(tmp_path, "2026-12-17-5.json", data)
    html = section(load_latest(tmp_path))
    assert "349 of 350" in html
    assert "(1 failed)" in html
    assert "failure" in html
    assert "bbbbbbb" in html
    overall = data["recovery"]["overall"]
    assert f"median {overall['recovery_latency']['median_s']:g} s" in html


def test_unknown_values_are_not_shown_as_given(tmp_path: Path) -> None:
    _write(tmp_path, "2026-12-17-5.json", _summary(job_result="<b>", commit="not-a-sha"))
    run = load_latest(tmp_path)
    assert run.job_result is None
    assert run.commit is None
    assert "<b>" not in section(run)


def test_a_broken_file_stops_the_build(tmp_path: Path) -> None:
    _write(tmp_path, "2026-12-17-5.json", _summary(passed="many"))
    with pytest.raises(SiteSourceError, match="passed"):
        load_latest(tmp_path)


def test_an_empty_folder_stops_the_build(tmp_path: Path) -> None:
    with pytest.raises(SiteSourceError, match="no nightly summary"):
        load_latest(tmp_path)


def test_without_a_folder_the_section_says_so() -> None:
    assert "No nightly summary was given" in section(None)


def test_the_cli_builds_the_page_with_the_nightly_folder(tmp_path: Path) -> None:
    folder = tmp_path / "nightly"
    _write(folder, "2026-12-17-5.json", _summary(tests=350, passed=350))
    out = tmp_path / "site" / "index.html"
    assert main(["site", "--root", str(REPO), "--out", str(out), "--nightly", str(folder)]) == 0
    page = out.read_text(encoding="utf-8")
    assert 'id="nightly"' in page
    assert "350 of 350" in page
