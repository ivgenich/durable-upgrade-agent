"""The headline's wrong patches by kind: counted from the records and annotations, beside the headline."""

import json
from dataclasses import replace
from pathlib import Path

from ddra.bench.site.blocks import short_block
from ddra.bench.site.evidence import collect
from ddra.bench.site.headline import headline_rows
from ddra.bench.site.wrong_kinds import short, text, wrong_kinds

from .conftest import REPO

ALGOLIA = "algolia__react-element-to-jsx-string__305 in run C"


def test_the_split_adds_up_to_the_headline() -> None:
    ev = collect(REPO)
    k = wrong_kinds(ev)
    assert k.total == ev.clean.model.graded.graded.accepted_wrong == 8
    assert (k.redesign, k.incorrect, k.unannotated) == (7, (ALGOLIA,), 0)
    assert (k.visible_passed, k.tests_untouched) == (8, 6)
    assert k.not_stored == ("29ki__29k__3418 in run C",)


def test_the_readme_keeps_the_headline_and_says_what_is_read() -> None:
    ev = collect(REPO)
    assert headline_rows(ev)[0].result.startswith("8 of 25 accepted patches")
    split = next(line for line in short_block(ev).splitlines() if line.startswith("**The wrong patches by kind"))
    assert "not a second measurement" in split
    assert "Measured: all 8 wrong patches pass the visible tests as run after the patch" in split
    assert "6 of the 8 edit no test file" in split
    assert "one author wrote the annotations" in split
    assert "keep no hidden-test output" in split
    assert "No patch is stored for 29ki__29k__3418 in run C" in split
    assert "All 8 stay in the headline." in split


def test_the_counts_follow_the_annotations(repo: Path) -> None:
    path = repo / "results" / "false-accepts.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for entry in data["entries"]:
        if (entry["run"], entry["case"]) == ("real-sonnet-5-5-v030-runB", "jo-sm__stylelint_d__709"):
            entry["kind"] = "incorrect_patch"
    data["entries"] = [
        e for e in data["entries"] if (e["run"], e["case"]) != ("real-sonnet-5-5-v030-runA", "jo-sm__stylelint_d__185")
    ]
    path.write_text(json.dumps(data), encoding="utf-8")
    ev = collect(repo)
    k = wrong_kinds(ev)
    assert (k.total, k.redesign, len(k.incorrect), k.unannotated) == (8, 5, 2, 1)
    assert "1 not annotated yet" in text(ev)
    assert headline_rows(ev)[0].result.startswith("8 of 25 accepted patches")


def test_no_wrong_patch_no_split() -> None:
    ev = collect(REPO)
    none = replace(ev, clean=replace(ev.clean, model=replace(ev.clean.model, wrong=())))
    assert text(none) == short(none) == ""
