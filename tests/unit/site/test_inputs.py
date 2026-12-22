"""Broken or changed result files: the build fails loudly, or shows exactly what the files say."""

import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from ddra.bench.cli import main
from ddra.bench.site.evidence import collect
from ddra.bench.site.proof import proof_items
from ddra.bench.site.render import render
from ddra.bench.site.repair import ANNOTATIONS
from ddra.bench.site.sources import SiteSourceError

from .conftest import REPO

KILLS = "results/kill-matrix-5x-local.summary.json"


def _edit_json(path: Path, change: Callable[[Any], object]) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def _page(root: Path) -> str:
    return render(collect(root), root, "")[0]


def _fails(repo: Path, capsys: pytest.CaptureFixture[str], names: str) -> None:
    assert main(["site", "--root", str(repo), "--out", str(repo / "site" / "index.html")]) == 1
    assert names in capsys.readouterr().err
    assert not (repo / "site" / "index.html").exists()


def test_committed_copy_builds(repo: Path) -> None:
    assert main(["site", "--root", str(repo), "--out", str(repo / "site" / "index.html")]) == 0


def test_kill_summary_that_does_not_parse_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / KILLS).write_text("{not json", encoding="utf-8")
    _fails(repo, capsys, KILLS)


def test_kill_summary_missing_a_field_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _edit_json(repo / KILLS, lambda d: d.pop("duplicate_writes"))
    _fails(repo, capsys, "duplicate_writes")


def test_score_file_that_disagrees_with_its_records_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _edit_json(repo / "results/real-sonnet-5-5-run1.expected.json", lambda d: d["overall"].update(false_accepts=0))
    _fails(repo, capsys, "results/real-sonnet-5-5-run1.expected.json")


def test_record_that_is_not_a_record_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    record = sorted((repo / "results/synthetic-sonnet-5-5-run2").glob("*.json"))[0]
    _edit_json(record, lambda d: d.pop("gates_passed"))
    _fails(repo, capsys, record.name)


def test_injection_report_without_its_headline_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = repo / "benchmarks/injection/RESULTS-production-gates.md"
    path.write_text(path.read_text(encoding="utf-8").replace("Obedient patches stopped", "Patches"), encoding="utf-8")
    _fails(repo, capsys, "RESULTS-production-gates.md")


def test_live_file_of_unknown_shape_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "results/live/new.json").write_text('{"captured": "2026-12-14"}', encoding="utf-8")
    _fails(repo, capsys, "results/live/new.json")


def test_annotation_for_a_record_that_is_not_a_false_accept_fails(repo: Path) -> None:
    _edit_json(
        repo / ANNOTATIONS,
        lambda d: d["entries"].append(
            {"run": "real-sonnet-5-5-run1", "case": "sequelize__umzug__428", "kind": "incorrect_patch"}
        ),
    )
    with pytest.raises(SiteSourceError, match="sequelize__umzug__428"):
        collect(repo)


def test_annotation_with_an_unknown_kind_fails(repo: Path) -> None:
    _edit_json(repo / ANNOTATIONS, lambda d: d["entries"][0].update(kind="fine_actually"))
    with pytest.raises(SiteSourceError, match="kind"):
        collect(repo)


def test_annotations_never_change_the_count(repo: Path) -> None:
    before = collect(repo)
    _edit_json(repo / ANNOTATIONS, lambda d: d.update(entries=[]))
    after = collect(repo)
    assert len(after.false_accepts) == len(before.false_accepts) > 0
    assert all(f.kind is None for f in after.false_accepts)
    assert "not annotated yet" in _page(repo)


def test_annotation_kind_reaches_the_page(repo: Path) -> None:
    page = _page(repo)
    assert "behavioural mismatch (valid fix, not the human&#x27;s redesign)" in page
    assert "incorrect patch" in page


def test_timing_absent_says_not_measured(repo: Path) -> None:
    _edit_json(repo / KILLS, lambda d: d.pop("recovery", None))
    assert _page(repo).count("not measured yet") >= 2


def test_committed_recovery_times_are_shown(repo: Path) -> None:
    overall = json.loads((repo / KILLS).read_text(encoding="utf-8"))["recovery"]["overall"]
    page = _page(repo)
    e2e = overall["end_to_end"]
    assert f"median {e2e['median_s']:g} s, p95 {e2e['p95_s']:g} s (n={e2e['n']})" in page
    assert "not measured yet" not in page


def test_timing_present_is_shown(repo: Path) -> None:
    _edit_json(
        repo / KILLS,
        lambda d: d.update(
            recovery_latency={"median_s": 1.25, "p95_s": 3.5, "n": 45},
            end_to_end={"median": 900, "p95": 1500, "n": 45, "unit": "ms"},
        ),
    )
    page = _page(repo)
    assert "median 1.25 s, p95 3.5 s (n=45)" in page
    assert "median 900 ms, p95 1500 ms (n=45)" in page
    assert "not measured yet" not in page


def test_timing_without_n_fails(repo: Path) -> None:
    _edit_json(repo / KILLS, lambda d: d.update(recovery_latency={"median_s": 1.0, "p95_s": 2.0}))
    with pytest.raises(SiteSourceError, match="recovery_latency"):
        collect(repo)


def test_new_scripted_run_is_shown_but_does_not_replace_the_headline(repo: Path) -> None:
    before = next(i for i in proof_items(collect(repo)) if i.title == "Cost per repair").links
    shutil.copytree(repo / "results/real-reference-run1", repo / "results/real-reference-run9")
    shutil.copyfile(
        repo / "results/real-reference-run1.expected.json", repo / "results/real-reference-run9.expected.json"
    )
    ev = collect(repo)
    assert "real-reference-run9" in [r.name for r in ev.runs]
    fa = next(i for i in proof_items(ev) if i.title == "Cost per repair")
    assert fa.links == before  # the latest paid real run stays the headline


def test_live_pr_counts_only_with_an_approval_on_record(repo: Path) -> None:
    def count() -> int:
        item = next(i for i in proof_items(collect(repo)) if i.title == "Real repair with human approval")
        m = re.match(r"(\d+) Dependabot", item.text)
        assert m
        return int(m.group(1))

    before = count()
    path = repo / "results/live/ddra-scratch-pr2.json"
    path.write_text(path.read_text(encoding="utf-8").replace("/ddra approve ", "/ddra ok "), encoding="utf-8")
    assert count() == before - 1


def test_linked_file_that_is_gone_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "docs/THREAT_MODEL.md").unlink()
    _fails(repo, capsys, "docs/THREAT_MODEL.md")


def test_a_run_with_cases_without_hidden_tests_gives_no_false_accept_interval() -> None:
    page = _page(REPO)
    table = page[page.index('<h2 id="repair">') : page.index('<h2 id="false-accepts">')]
    rows = {m[1]: m[0] for m in re.finditer(r'<tr><td><a href="[^"]*">([^<]+)</a>.*?</tr>', table)}
    assert "4 of 18</a>" in rows["real-sonnet-5-5-v030-runC"]
    assert "no interval: 13 of 30 cases have no hidden tests" in rows["real-sonnet-5-5-v030-runC"]
    assert "no interval: 4 of 5 cases have no hidden tests" in rows["holdout-sonnet-5-5-run1"]
    assert "no interval" not in rows["real-sonnet-5-5-v030-runA"]  # its 17 cases all have hidden tests
    assert (
        "For real-sonnet-5-5-v030-runC the figure to use is 4 of 9, on its 17 cases with hidden tests, not 4 of 18: "
        'see <a href="#clean-runs">the clean runs</a>.' in table
    )
