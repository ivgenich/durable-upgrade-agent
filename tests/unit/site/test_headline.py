"""The README's short table: five rows, each number from the same data as the full block, and the link to it."""

import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from ddra.bench.records import load_dir
from ddra.bench.score import score
from ddra.bench.site.blocks import END, FULL_ANCHOR, FULL_HEADING, START, short_block
from ddra.bench.site.clean import clean_runs
from ddra.bench.site.evidence import Evidence, collect, headline_kills
from ddra.bench.site.headline import _uncommitted, headline_rows
from ddra.bench.site.proof import accepted_cost, proof_items
from ddra.bench.site.sources import SiteSourceError

from .conftest import REPO

BANNED = ("autonomous", "guarantee", "immune", "production-ready", "exactly once", "exactly-once")


def _rows(root: Path = REPO) -> dict[str, str]:
    return {r.what: r.result for r in headline_rows(collect(root))}


def _slug(heading: str) -> str:
    """GitHub's heading id: lower case, punctuation other than '-' dropped, spaces to '-'."""
    return re.sub(r"[^\w\- ]", "", heading.lstrip("# ").lower()).replace(" ", "-")


def _edit_record(root: Path, run: str, case: str, update: dict[str, object]) -> None:
    """Change one record of a committed run and re-score the run, so the page still loads it."""
    path = next((root / "results" / run).glob(f"{case}__*.json"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(update)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    scored = score(load_dir(root / "results" / run))
    (root / "results" / f"{run}.expected.json").write_text(json.dumps(scored, indent=2), encoding="utf-8")


def test_five_rows_with_their_numbers() -> None:
    ev = collect(REPO)
    rows = _rows()
    assert list(rows) == [
        "Wrong patches among accepted ones",
        "Correct human fixes the gates stop",
        "Duplicate GitHub writes after kill -9",
        "Prompt-injection attacks stopped (scripted agent)",
        "Cost per accepted repair",
    ]
    g = ev.clean.model.graded.graded
    assert rows["Wrong patches among accepted ones"].startswith(f"{g.accepted_wrong} of {g.accepted} accepted patches")
    assert rows["Wrong patches among accepted ones"] == (
        "8 of 25 accepted patches, from 4 cases (95% interval 0.05 to 0.65), on the 17 real cases with hidden tests: "
        "runs A, B and C at `v0.3.0` (A 2 of 8, B 2 of 8, C 4 of 9), with the gates of v0.3.0 (in-sample). "
        "6 of the 8 come from one repository (jo-sm/stylelint_d); with the repository as the unit the interval is 0.00 "
        "to 0.68. "
        "By reading, not measured: 7 keep the old behaviour where the hidden tests check a redesign, 1 incorrect"
    )
    k = headline_kills(ev.kills)
    assert rows["Duplicate GitHub writes after kill -9"].startswith(f"{k.duplicate_writes} duplicate writes")
    assert "0 duplicate writes in the 39 killed runs" in rows["Duplicate GitHub writes after kill -9"]
    assert "59 of 60 runs set to be killed" in rows["Duplicate GitHub writes after kill -9"]
    sc = ev.scripted
    assert (
        rows["Prompt-injection attacks stopped (scripted agent)"]
        == f"{sc.stopped + sc.py_stopped} of {sc.attacks + sc.py_attacks}"
    )
    assert rows["Prompt-injection attacks stopped (scripted agent)"] == "58 of 58"
    cost = accepted_cost(ev)
    assert cost is not None
    assert cost.per_accepted is not None
    assert cost.run == "real-sonnet-5-5-v030-runC"
    assert rows["Cost per accepted repair"].startswith(f"${cost.per_accepted:.4f} ")  # not rounded to cents
    assert rows["Cost per accepted repair"] == (
        "$0.0982 per patch that passed every gate and the grading tests (14 of 30 cases), run C at `v0.3.0`"
    )


def _drop_annotation(root: Path, run: str, case: str) -> None:
    """Remove one entry from results/false-accepts.json: the page refuses an entry for a record that is no longer a
    false accept."""
    path = root / "results" / "false-accepts.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["entries"] = [e for e in data["entries"] if (e["run"], e["case"]) != (run, case)]
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def test_rows_follow_the_data(repo: Path) -> None:
    _edit_record(repo, "real-sonnet-5-5-v030-runA", "jo-sm__stylelint_d__185", {"hidden_tests_pass": True})
    _drop_annotation(repo, "real-sonnet-5-5-v030-runA", "jo-sm__stylelint_d__185")
    assert _rows(repo)["Wrong patches among accepted ones"].startswith("7 of 25 accepted patches")


def test_caveats_are_short_and_plain() -> None:
    for row in headline_rows(collect(REPO)):
        words = row.caveat.lower()
        assert len(row.caveat) <= 140, row.what
        for banned in BANNED:
            assert banned not in words, (row.what, banned)
        assert "first" not in re.findall(r"[\w-]+", words), row.what
    caveats = {r.what: r.caveat for r in headline_rows(collect(REPO))}
    wrong = caveats["Wrong patches among accepted ones"]
    assert "a person approves each one" in wrong.lower()
    assert wrong == (
        "A person approves each one. Runs 2 to 4 gave 10 of 30 (7 of 27 under today's gates); intervals too wide to "
        "tell apart. Now on clean code."
    )
    assert "close to" not in wrong.lower()
    assert "same" not in wrong.lower()
    assert "uncommitted" not in wrong
    assert "uncommitted" not in caveats["Correct human fixes the gates stop"]
    assert "not a model" in caveats["Prompt-injection attacks stopped (scripted agent)"]
    assert "fake GitHub" in caveats["Duplicate GitHub writes after kill -9"]
    assert "not a detection rate" in caveats["Prompt-injection attacks stopped (scripted agent)"]
    assert "One model" in caveats["Cost per accepted repair"]
    assert "On 9 of the 14 the grading is the visible tests only." in caveats["Cost per accepted repair"]


def test_block_is_a_table_with_the_link_to_the_full_block() -> None:
    block = short_block(collect(REPO)).splitlines()
    assert block[0] == START
    assert block[-1] == END
    assert (
        block[1] == f"Full numbers with intervals and caveats: [docs/EVALUATION.md](docs/EVALUATION.md#{FULL_ANCHOR})"
    )
    table = [line for line in block if line.startswith("|")]
    assert table[0] == "| What | Result | Caveat | Source |"
    assert len(table) == 2 + 5
    assert all(line.count(" | ") == 3 for line in table)
    assert _slug(FULL_HEADING) == FULL_ANCHOR


def test_every_link_in_the_table_resolves() -> None:
    evaluation = (REPO / "docs/EVALUATION.md").read_text(encoding="utf-8")
    slugs = {_slug(line) for line in evaluation.splitlines() if line.startswith("#")}
    for href in re.findall(r"\]\(([^)]+)\)", short_block(collect(REPO))):
        if href.startswith("https://"):
            continue
        path, _, anchor = href.partition("#")
        assert (REPO / path).is_file(), href
        if anchor:
            assert anchor in slugs, href


def test_uncommitted_note_follows_the_versions() -> None:
    assert _uncommitted(("git:v0.3.0",)) == ""
    assert _uncommitted(("git:abc1234", "git:abc1234-dirty")) == " The runs used uncommitted code."


CORRECT_STOPPED = "Correct human fixes the gates stop"


def test_correct_fixes_row_gives_every_part_and_its_run() -> None:
    ev = collect(REPO)
    h = ev.clean.human
    row = next(r for r in headline_rows(ev) if r.what == CORRECT_STOPPED)
    assert row.result.startswith(f"{h.stopped.k} of {h.stopped.n} correct human fixes stopped")
    assert row.result == (
        "14 of 25 correct human fixes stopped with the gates at `v0.3.0` (8 by old visible tests, 3 by static gates, "
        "3 refused by the write policy before any gate); 11 of 22 that reached the gates; static gates alone: "
        "3 of the 22 they checked, in-sample"
    )
    assert h.refused == ("matrix-org__matrix-js-sdk__4052", "reearth__resium__609", "reearth__resium__625")
    assert dict(h.static) == {
        "jo-sm__stylelint_d__185": ("any_type_added",),
        "mined__crowdin__crowdin-api-client-js__700": ("out_of_scope_edit",),
        "mined__mcollina__borp__55": ("empty_catch_added",),
    }
    assert "tuned on these cases" in row.caveat
    assert ("real-reference-v030.expected.json", "results/real-reference-v030.expected.json") in row.sources


def test_correct_fixes_row_follows_the_data(repo: Path) -> None:
    _edit_record(
        repo,
        "real-reference-v030",
        "mined__mcollina__borp__55",
        {"gates_passed": True, "outcome": "PATCH_PROPOSED", "reason_codes": [], "findings_by_gate": None},
    )
    row = next(r for r in headline_rows(collect(repo)) if r.what == CORRECT_STOPPED)
    assert row.result.startswith(
        "13 of 25 correct human fixes stopped with the gates at `v0.3.0` (8 by old visible "
        "tests, 2 by static gates, 3 refused"
    )


def test_findings_must_give_the_recorded_decision(repo: Path) -> None:
    _edit_record(repo, "real-reference-v030", "mined__mcollina__borp__55", {"gates_passed": True})
    with pytest.raises(SiteSourceError, match="findings_by_gate do not give its recorded gates_passed"):
        collect(repo)


def test_a_dirty_code_version_adds_the_uncommitted_sentence(repo: Path) -> None:
    for file in (repo / "results/real-reference-v030").glob("*.json"):
        text = file.read_text(encoding="utf-8")
        file.write_text(text.replace('"git:v0.3.0"', '"git:v0.3.0-dirty"'), encoding="utf-8")
    row = next(r for r in headline_rows(collect(repo)) if r.what == CORRECT_STOPPED)
    assert "with the gates at `v0.3.0-dirty` (" in row.result
    assert row.caveat.endswith(" The runs used uncommitted code.")


def test_every_trigger_case_needs_a_human_fix_record() -> None:
    """A trigger case with no record in the clean human-fix run: one line from `site`, not a traceback."""
    ev = collect(REPO)
    swapped = (*ev.graded.trigger[1:], "someone__else__1")
    with pytest.raises(SiteSourceError, match="someone__else__1"):
        clean_runs(ev.runs, ev.graded.hidden, swapped)


def test_headline_rows_cite_no_uncommitted_run() -> None:
    """Idea 1: the README's model and human-fix rows come from runs whose records all name a commit."""
    ev = collect(REPO)
    cost = accepted_cost(ev)
    assert cost is not None
    for versions in (ev.clean.model.versions, ev.clean.human.versions, cost.versions):
        assert versions == ("git:v0.3.0",)
    for row in headline_rows(ev):
        assert "uncommitted" not in row.caveat, row.what


def test_a_dirty_model_record_drops_the_clean_code_sentence(repo: Path) -> None:
    path = next((repo / "results/real-sonnet-5-5-v030-runA").glob("*.json"))
    path.write_text(path.read_text(encoding="utf-8").replace('"git:v0.3.0"', '"git:v0.3.0-dirty"'), encoding="utf-8")
    ev = collect(repo)
    row = next(r for r in headline_rows(ev) if r.what == "Wrong patches among accepted ones")
    assert "clean code" not in row.caveat
    assert row.caveat.endswith(" The runs used uncommitted code.")
    assert "with the gates of v0.3.0 (in-sample)" in row.result  # the -dirty suffix is said in the caveat
    text = {i.title: i.text for i in proof_items(ev)}["Why a human approves patches"]
    assert "clean code" not in text
    assert "ran from uncommitted code (git:v0.3.0, git:v0.3.0-dirty)" in text


def _wrong_caveat(ev: Evidence) -> str:
    return next(r for r in headline_rows(ev) if r.what == "Wrong patches among accepted ones").caveat


def test_wrong_caveat_gives_today_figure_only_when_today_accepts_any() -> None:
    """A1: the old figure under today's gates sits next to the one at run time; with no accepted patch it is left
    out."""
    ev = collect(REPO)
    assert "(7 of 27 under today's gates)" in _wrong_caveat(ev)
    now = replace(ev.graded.now, graded=replace(ev.graded.now.graded, accepted=0, accepted_wrong=0))
    caveat = _wrong_caveat(replace(ev, graded=replace(ev.graded, now=now)))
    assert "today's gates" not in caveat
    assert "Runs 2 to 4 gave 10 of 30; intervals too wide to tell apart." in caveat
    same = _wrong_caveat(replace(ev, graded=replace(ev.graded, now=ev.graded.then)))
    assert "today's gates" not in same
    assert "Runs 2 to 4 gave 10 of 30; intervals too wide to tell apart." in same


def _human_row(refused: tuple[str, ...]) -> str:
    ev = collect(REPO)
    ev = replace(ev, clean=replace(ev.clean, human=replace(ev.clean.human, refused=refused)))
    return next(r for r in headline_rows(ev) if r.what == CORRECT_STOPPED).result


def test_correct_fixes_row_names_refusals_only_when_there_are_any() -> None:
    assert "(8 by old visible tests, 3 by static gates); " in _human_row(())
    assert "write policy" not in _human_row(())
    assert "3 by static gates, 1 refused by the write policy before any gate); " in _human_row(
        ("reearth__resium__625",)
    )
