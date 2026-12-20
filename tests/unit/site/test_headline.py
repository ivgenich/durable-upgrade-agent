"""The README's short table: five rows, each number from the same data as the full block, and the link to it."""

import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from ddra.bench.ablation.datasets import GROUPS
from ddra.bench.site.blocks import END, FULL_ANCHOR, FULL_HEADING, START, short_block
from ddra.bench.site.evidence import MODEL_GROUP, Evidence, collect, headline_kills
from ddra.bench.site.headline import _uncommitted, headline_rows
from ddra.bench.site.proof import accepted_cost, human_fixes
from ddra.bench.site.sources import SiteSourceError

from .conftest import REPO

BANNED = ("autonomous", "guarantee", "immune", "production-ready", "exactly once", "exactly-once")


def _rows(root: Path = REPO) -> dict[str, str]:
    return {r.what: r.result for r in headline_rows(collect(root))}


def _slug(heading: str) -> str:
    """GitHub's heading id: lower case, punctuation other than '-' dropped, spaces to '-'."""
    return re.sub(r"[^\w\- ]", "", heading.lstrip("# ").lower()).replace(" ", "-")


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
    then, now = ev.graded.then.graded, ev.graded.now.graded
    assert rows["Wrong patches among accepted ones"].startswith(
        f"{then.accepted_wrong} of {then.accepted} accepted patches with the gates at run time; "
        f"{now.accepted_wrong} of {now.accepted} with today's gates"
    )
    assert (
        "10 of 30 accepted patches with the gates at run time; 7 of 27 with today's gates"
        in rows["Wrong patches among accepted ones"]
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
    assert rows["Cost per accepted repair"].startswith(f"${cost.per_accepted:.2f} ")  # rounded: 11 cases
    assert rows["Cost per accepted repair"].startswith("$0.12 per patch that passed every gate")


def test_rows_follow_the_data(repo: Path) -> None:
    rel = repo / "results/ablation/today-gates.json"
    data = json.loads(rel.read_text(encoding="utf-8"))
    data["model_patches"]["changed"] = [
        c for c in data["model_patches"]["changed"] if c["case_id"] != "algolia__react-element-to-jsx-string__305"
    ]
    rel.write_text(json.dumps(data), encoding="utf-8")
    assert "7 of 27 with today's gates" not in _rows(repo)["Wrong patches among accepted ones"]


def test_caveats_are_short_and_plain() -> None:
    for row in headline_rows(collect(REPO)):
        words = row.caveat.lower()
        assert len(row.caveat) <= 140, row.what
        for banned in BANNED:
            assert banned not in words, (row.what, banned)
        assert "first" not in re.findall(r"[\w-]+", words), row.what
    caveats = {r.what: r.caveat for r in headline_rows(collect(REPO))}
    assert "a person approves each one" in caveats["Wrong patches among accepted ones"].lower()
    assert "The 10 wrong patches come from only 4 cases" in caveats["Wrong patches among accepted ones"]
    assert "uncommitted code" in caveats["Wrong patches among accepted ones"]
    assert "not a model" in caveats["Prompt-injection attacks stopped (scripted agent)"]
    assert "fake GitHub" in caveats["Duplicate GitHub writes after kill -9"]
    assert "not a detection rate" in caveats["Prompt-injection attacks stopped (scripted agent)"]
    assert "One model" in caveats["Cost per accepted repair"]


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


def _with_versions(ev: Evidence, versions: list[str]) -> Evidence:
    """The evidence with the model runs' code versions set in turn from `versions`."""
    members = next(gr.members for gr in GROUPS if gr.name == MODEL_GROUP)
    i = 0
    runs = []
    for run in ev.runs:
        if run.name in members:
            records = []
            for f, rec in run.records:
                records.append((f, rec.model_copy(update={"code_version": versions[i % len(versions)]})))
                i += 1
            run = replace(run, records=records)
        runs.append(run)
    return replace(ev, runs=runs)


def test_uncommitted_note_follows_the_records() -> None:
    ev = collect(REPO)
    assert _uncommitted(_with_versions(ev, ["git:abc1234"])) == ""
    assert _uncommitted(_with_versions(ev, ["git:abc1234", "git:abc1234-dirty"])) == " Some runs used uncommitted code."
    assert _uncommitted(_with_versions(ev, ["git:abc1234-dirty"])) == " The runs used uncommitted code."
    members = next(gr.members for gr in GROUPS if gr.name == MODEL_GROUP)
    with pytest.raises(ValueError, match="no records found"):
        _uncommitted(replace(ev, runs=[r for r in ev.runs if r.name not in members]))


CORRECT_STOPPED = "Correct human fixes the gates stop"


def test_correct_fixes_row_gives_both_figures_and_their_scope() -> None:
    ev = collect(REPO)
    h, today = human_fixes(ev), ev.graded.human_today
    row = next(r for r in headline_rows(ev) if r.what == CORRECT_STOPPED)
    assert row.result == (
        f"{h.rejected} of {h.correct} correct human fixes stopped with the gates at `c26c97d-dirty` "
        f"({h.visible} of them by old visible tests, {h.static_alone} by static gates); "
        f"today's static gates stop {today.k} of {today.n}, in-sample"
    )
    assert row.result == (
        "18 of 25 correct human fixes stopped with the gates at `c26c97d-dirty` (10 of them by old visible tests, "
        "8 by static gates); today's static gates stop 4 of 25, in-sample"
    )
    assert "uncommitted code" in row.caveat  # the run's code version ends in -dirty
    assert "tuned on these cases" in row.caveat


def test_correct_fixes_row_follows_the_data(repo: Path) -> None:
    path = repo / "results/ablation/today-gates.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["human_fixes"]["today"]["codes"]["reearth__resium__609"]
    path.write_text(json.dumps(data), encoding="utf-8")
    row = next(r for r in headline_rows(collect(repo)) if r.what == CORRECT_STOPPED)
    assert row.result.endswith("today's static gates stop 3 of 25, in-sample")


def test_a_clean_code_version_drops_the_uncommitted_sentence(repo: Path) -> None:
    for file in (repo / "results/real-reference-run3").glob("*.json"):
        text = file.read_text(encoding="utf-8")
        file.write_text(text.replace('"git:c26c97d-dirty"', '"git:c26c97d"'), encoding="utf-8")
    row = next(r for r in headline_rows(collect(repo)) if r.what == CORRECT_STOPPED)
    assert "with the gates at `c26c97d` (" in row.result
    assert "uncommitted" not in row.caveat


def test_human_fix_cases_must_be_the_trigger_cases() -> None:
    """Same count, different cases: still an error, one line from `site`, not a traceback."""
    ev = collect(REPO)
    swapped = (*ev.graded.trigger[1:], "someone__else__1")
    bad = replace(ev, graded=replace(ev.graded, trigger=swapped))
    with pytest.raises(SiteSourceError, match="someone__else__1"):
        headline_rows(bad)
