from pathlib import Path

from ddra.bench.signals.release_notes import (
    extract_from_snapshot,
    load_notes,
    match,
    names_in_range,
    touched_identifiers,
)

LOG = """# Changelog

## 3.0.0

### BREAKING CHANGES

- `oldThing()` was removed, use `newThing`
- other change

### Features

- added `extraOption`

## 2.1.0

- `inRangeToo` fixed, breaking for `legacyMode`

## 2.0.0

- `tooOld` changed
"""


def test_only_entries_inside_the_range_count() -> None:
    notes = names_in_range(LOG, "2.0.0", "3.0.0")
    assert notes.sections == 2
    assert "tooOld" not in notes.all
    assert {"oldThing", "newThing", "extraOption", "inRangeToo", "legacyMode"} <= notes.all


def test_breaking_names_come_from_breaking_sections_and_lines() -> None:
    notes = names_in_range(LOG, "2.0.0", "3.0.0")
    assert notes.breaking == {"oldThing", "newThing", "inRangeToo", "legacyMode"}


def test_match_reports_touched_names_only() -> None:
    notes = names_in_range(LOG, "2.0.0", "3.0.0")
    touched = touched_identifiers({"a.js": b"x = oldThing()\nkeep\n"}, {"a.js": b"x = newThing()\nkeep\n"})
    assert "keep" not in touched
    row = match(notes, touched)
    assert row["matched_breaking"] == ["newThing", "oldThing"]


def test_no_changelog_means_no_notes(tmp_path: Path) -> None:
    assert match(load_notes(tmp_path / "none.txt", "1.0.0", "2.0.0"), set()) == {"notes": "no notes available"}


def test_extract_copies_the_packages_changelog(tmp_path: Path) -> None:
    pkg = tmp_path / "node_modules" / "@scope" / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "CHANGELOG.md").write_text(LOG)
    dest = tmp_path / "out" / "case.txt"
    assert extract_from_snapshot(tmp_path, "@scope/pkg", dest)
    assert dest.read_text() == LOG
    assert not extract_from_snapshot(tmp_path, "missing", tmp_path / "x.txt")
