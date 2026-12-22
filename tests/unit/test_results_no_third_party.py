"""Committed files under results/ hold no third-party content (CI runs this with the unit tests).

A real case's files are upstream code: its records name them by hash (bench.fingerprint) and never embed them.
These rules catch a regression:

- the known content field (`patch_b64`) is empty in every real-suite record, and a real record with edits has its
  `third_party` fingerprint;
- size: no single string, no record's strings taken together (content split over many fields or list items), and
  no non-JSON file is big enough to hold a file body; our own `patch_b64` files stay small, one by one and in sum;
- content: where the case checkouts are on disk (`<work dir>/real/<task>/src`, after `ddra-bench cases fetch`), the
  lines of a record (or of a report naming the case) that are lines of that case's upstream files, diff markers
  stripped, stay under a small total. Today's largest is a model diff with under 900 such characters. Without the
  checkouts (CI) this rule is skipped and the size rules stand alone.
"""

import base64
import json
from collections.abc import Callable, Iterator
from functools import cache
from pathlib import Path
from typing import Any

import pytest

from ddra.core.paths import work_dir

ROOT = Path(__file__).parents[2]
RESULTS = ROOT / "results"
CHECKOUTS = (work_dir("real"), work_dir("real-python"))  # DDRA_WORK_DIR, else ./.cache (run from the repo root)
MAX_STRING = 8 * 1024  # longest string in any committed JSON; today's longest (a model diff) is about 2 KB
MAX_RECORD_TEXT = 16 * 1024  # all strings of one JSON file together; today's largest is about 4 KB
MAX_OTHER_FILE = 16 * 1024  # a REPORT.md, NOTICE.md or JUnit XML; today's largest is about 9 KB
MAX_EMBEDDED_FILE = 4 * 1024  # a `patch_b64` file body in our own (synthetic, injection) records
MAX_EMBEDDED_TOTAL = 8 * 1024  # all `patch_b64` bodies of one record; today's largest is under 400 bytes
MAX_UPSTREAM_CHARS = 2 * 1024  # characters in lines that are lines of the case's upstream files
MIN_LINE = 16  # shorter lines (`});`, `}`) say nothing about where a text came from
MAX_UPSTREAM_FILE = 512 * 1024


def _strings(value: object, where: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str):
                yield f"{where}<key>", k  # content can sit in keys as well as values
            yield from _strings(v, f"{where}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(v, f"{where}[{i}]")
    elif isinstance(value, str):
        yield where, value


@cache
def upstream_lines(case_id: str) -> frozenset[str] | None:
    """The stripped lines (MIN_LINE or longer) of every file in the case's base checkout; None if not on disk."""
    src = next((s for root in CHECKOUTS if (s := root / case_id / "src").is_dir()), None)
    if src is None:
        return None
    found: set[str] = set()
    for path in src.rglob("*"):
        parts = path.relative_to(src).parts
        if "node_modules" in parts or ".git" in parts or not path.is_file():
            continue
        if path.stat().st_size <= MAX_UPSTREAM_FILE:
            found.update(line.strip() for line in path.read_bytes().decode("utf-8", "replace").splitlines())
    return frozenset(line for line in found if len(line) >= MIN_LINE)


LinesOf = Callable[[str], frozenset[str] | None]


def upstream_chars(text: str, upstream: frozenset[str]) -> int:
    total = 0
    for raw in text.splitlines():
        line = raw.strip()
        line = line[1:].strip() if line[:1] in ("+", "-") else line  # a diff's removed, added or context line
        if len(line) >= MIN_LINE and line in upstream:
            total += len(line)
    return total


def _upstream_problems(text: str, case_ids: list[str], lines_of: LinesOf = upstream_lines) -> list[str]:
    found = []
    for case_id in case_ids:
        upstream = lines_of(case_id)
        if upstream is not None and (n := upstream_chars(text, upstream)) > MAX_UPSTREAM_CHARS:
            found.append(f"{n} characters of {case_id}'s upstream lines")
    return found


def problems(doc: object, lines_of: LinesOf = upstream_lines, max_text: int = MAX_RECORD_TEXT) -> list[str]:
    strings = list(_strings(doc, "$"))
    found = [f"{where}: {len(s)} chars" for where, s in strings if len(s) > MAX_STRING]
    if (total := sum(len(s) for _, s in strings)) > max_text:
        found.append(f"{total} chars of text in one record")
    if not isinstance(doc, dict):
        return found
    files = doc.get("patch_b64") or {}
    if doc.get("suite") == "real" and files:
        found.append(f"patch_b64 holds {len(files)} upstream file(s) in a real-suite record")
    bodies = {path: base64.b64decode(body) for path, body in files.items()} if isinstance(files, dict) else {}
    found += [f"patch_b64[{p}] embeds a file over {MAX_EMBEDDED_FILE} bytes" for p, b in bodies.items()
              if len(b) > MAX_EMBEDDED_FILE]  # fmt: skip
    if sum(map(len, bodies.values())) > MAX_EMBEDDED_TOTAL:
        found.append(f"patch_b64 embeds over {MAX_EMBEDDED_TOTAL} bytes in all")
    transcribed = doc.get("source") == "spike-transcription"  # copied by hand from the spike: never had a patch
    if doc.get("suite") == "real" and doc.get("edited_files") and not doc.get("third_party") and not transcribed:
        found.append("a real-suite record with edits but no third_party fingerprint")
    if isinstance(case_id := doc.get("case_id"), str):
        text = (
            "\n".join(s for _, s in strings) + "\n" + "\n".join(b.decode("utf-8", "replace") for b in bodies.values())
        )
        found += _upstream_problems(text, [case_id], lines_of)
    return found


def other_file_problems(text: str, case_ids: list[str], lines_of: LinesOf = upstream_lines) -> list[str]:
    found = [f"{len(text)} chars"] if len(text) > MAX_OTHER_FILE else []
    return found + _upstream_problems(text, [c for c in case_ids if c in text], lines_of)


def _case_ids() -> list[str]:
    return sorted(p.name for root in CHECKOUTS if root.is_dir() for p in root.iterdir() if p.is_dir())


FILES = sorted(p for p in RESULTS.rglob("*") if p.is_file())
JSON_FILES = [p for p in FILES if p.suffix == ".json"]
JSONL_FILES = [p for p in FILES if p.suffix == ".jsonl"]
OTHER_FILES = [p for p in FILES if p.suffix not in (".json", ".jsonl")]


MAX_MATRIX_FILE = 256 * 1024  # all strings of one e2e matrix file together; run 1's is under 20 KB
# One capture holds the scratch PR's own comments and one run's audit rows (17,247 characters with the status check on).
MAX_CAPTURE_TEXT = 20 * 1024
CAPTURE_LISTS = ("snapshots", "requests", "model_calls")


def matrix_shape(doc: dict[str, Any]) -> list[str]:
    """The shape the per-capture rule relies on: lists where captures sit, a dict of parts."""
    if not isinstance(doc.get("scenarios"), list):
        return ["scenarios is not a list"]
    found: list[str] = []
    for entry in doc["scenarios"]:
        rec = entry.get("record") if isinstance(entry, dict) else None
        if not isinstance(rec, dict):
            found.append("a scenario without a record object")
            continue
        parts = rec.get("parts", {})
        if not isinstance(parts, dict):
            found.append("parts is not an object")
            continue
        for part in [rec, *parts.values()]:
            if not isinstance(part, dict):
                found.append("a part is not an object")
                continue
            found += [f"{key} is not a list" for key in CAPTURE_LISTS if not isinstance(part.get(key, []), list)]
            if "parts" in part and part is not rec:
                found.append("parts inside a part")
    return found


def matrix_units(doc: dict[str, Any]) -> Iterator[object]:
    """An e2e matrix file (results/live/e2e-matrix-*.json) holds one capture per scenario and part: each snapshot,
    request-log line and model-log line is one record, held to the rules like a .jsonl line; the rest of each
    scenario and of each part, and the file's own fields, are one record each."""
    yield {k: v for k, v in doc.items() if k != "scenarios"}
    for entry in doc.get("scenarios") or []:
        yield {k: v for k, v in entry.items() if k != "record"}
        rec = entry.get("record") or {}
        for part in [rec, *(rec.get("parts") or {}).values()]:
            for key in CAPTURE_LISTS:
                yield from part.get(key) or []
            yield {k: v for k, v in part.items() if k not in (*CAPTURE_LISTS, "parts")}


def matrix_problems(doc: dict[str, Any]) -> list[str]:
    if shape := matrix_shape(doc):
        return shape
    found = [p for unit in matrix_units(doc) for p in problems(unit, max_text=MAX_CAPTURE_TEXT)]
    if (total := sum(len(s) for _, s in _strings(doc, "$"))) > MAX_MATRIX_FILE:
        found.append(f"{total} chars of text in one matrix file")
    return found


@pytest.mark.parametrize("path", JSON_FILES, ids=[p.relative_to(RESULTS).as_posix() for p in JSON_FILES])
def test_committed_results_hold_no_third_party_content(path: Path) -> None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if path.name.startswith("e2e-matrix-") and isinstance(doc, dict):
        assert matrix_problems(doc) == []
        return
    assert problems(doc) == []


def test_a_matrix_file_is_judged_capture_by_capture() -> None:
    big = {"comments": [{"first_line": "y" * (MAX_STRING - 1)} for _ in range(3)]}  # 24 KB in one capture
    small = {"comments": [{"first_line": "y" * 4000}]}
    record = {"snapshots": [small, small, small, small, small]}
    doc: dict[str, Any] = {"cases": [], "scenarios": [{"id": "01", "record": record}]}
    assert matrix_problems(doc) == []  # 20 KB, spread over five captures
    doc["scenarios"][0]["record"]["parts"] = {"a": {"snapshots": [big]}}  # a nested part is judged too
    assert any("chars of text in one record" in p for p in matrix_problems(doc))


def test_a_matrix_file_has_a_whole_file_ceiling_and_a_fixed_shape() -> None:
    captures = [{"comments": [{"first_line": "y" * 4000}]} for _ in range(70)]  # 280 KB in small captures
    doc: dict[str, Any] = {"cases": [], "scenarios": [{"id": "01", "record": {"snapshots": captures}}]}
    assert matrix_problems(doc)[-1].endswith("chars of text in one matrix file")
    assert matrix_problems({"scenarios": {"01": {}}}) == ["scenarios is not a list"]
    assert matrix_problems({"scenarios": [{"record": {"snapshots": "x" * 9000}}]}) == ["snapshots is not a list"]
    assert matrix_problems({"scenarios": [{"record": {"parts": [{"snapshots": []}]}}]}) == ["parts is not an object"]


@pytest.mark.parametrize("path", JSONL_FILES, ids=[p.relative_to(RESULTS).as_posix() for p in JSONL_FILES])
def test_committed_jsonl_records_hold_no_third_party_content(path: Path) -> None:
    """Each line of a .jsonl file is one record, held to the same rules as a .json record."""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            assert problems(json.loads(line)) == []


@pytest.mark.parametrize("path", OTHER_FILES, ids=[p.relative_to(RESULTS).as_posix() for p in OTHER_FILES])
def test_committed_reports_hold_no_third_party_content(path: Path) -> None:
    assert other_file_problems(path.read_bytes().decode("utf-8", "replace"), _case_ids()) == []


UPSTREAM = "\n".join(f"const value{i} = require('./module-{i}').build({i});" for i in range(200))
FAKE_LINES = {"acme__lib__1": frozenset(line for line in UPSTREAM.splitlines())}


def test_the_guard_catches_embedded_upstream_files() -> None:
    small = base64.b64encode(b"module.exports = 1\n").decode()
    fingerprinted = {"suite": "real", "edited_files": ["index.js"], "third_party": {"files": []}}
    assert problems({**fingerprinted, "patch_b64": {"index.js": small}})  # small, but upstream: never embedded
    big = base64.b64encode(b"x" * (MAX_EMBEDDED_FILE + 1)).decode()
    assert problems({"suite": "synthetic", "patch_b64": {"a.js": big}})
    assert problems({"suite": "injection", "details": {"summary": "y" * (MAX_STRING + 1)}})
    assert problems({"suite": "real", "edited_files": ["a.js"], "patch_b64": None})  # no fingerprint either
    ok = {"suite": "real", "edited_files": ["a.js"], "third_party": {"files": []}, "patch_diff": "@@ -1 +1 @@\n"}
    assert problems(ok) == []


def test_the_guard_catches_content_split_into_small_pieces() -> None:
    """A 45 KB file in 8 KB list items, or in 4 KB `patch_b64` parts, is still too much text for one record."""
    split = [("z" * (MAX_STRING - 1)) for _ in range(6)]
    assert problems({"suite": "real", "third_party": {"files": []}, "notes": split})
    parts = {f"a{i}.js": base64.b64encode(b"x" * 3000).decode() for i in range(3)}  # 9 KB under 16 KB of text
    assert problems({"suite": "synthetic", "patch_b64": parts}) == [
        f"patch_b64 embeds over {MAX_EMBEDDED_TOTAL} bytes in all"
    ]


def test_the_guard_catches_a_diff_that_deletes_an_upstream_file() -> None:
    """A model diff under every size limit, made of the upstream file's own lines."""
    diff = "--- a/lib.js\n+++ /dev/null\n@@ -1,200 +0,0 @@\n" + "".join(
        f"-{line}\n" for line in UPSTREAM.splitlines()[:60]
    )
    record = {"suite": "real", "case_id": "acme__lib__1", "edited_files": ["lib.js"], "third_party": {"files": []},
              "patch_diff": diff}  # fmt: skip
    assert len(diff) < MAX_STRING
    deleted = sum(len(line) for line in UPSTREAM.splitlines()[:60])
    assert problems(record, FAKE_LINES.get) == [f"{deleted} characters of acme__lib__1's upstream lines"]
    small = {**record, "patch_diff": "".join(f" {line}\n" for line in UPSTREAM.splitlines()[:20])}
    assert problems(small, FAKE_LINES.get) == []  # a few context lines are fine
    assert problems(record, lambda _case: None) == []  # no checkout on disk: the rule is skipped
    assert other_file_problems(f"acme__lib__1\n{diff}", ["acme__lib__1"], FAKE_LINES.get)
    assert other_file_problems(diff, ["acme__lib__1"], FAKE_LINES.get) == []  # a report that names no case


def test_the_guard_reads_dict_keys_too() -> None:
    """P6: upstream lines, or a big text, stored as the keys of an object."""
    lines = {line: 1 for line in UPSTREAM.splitlines()}
    record = {"suite": "real", "case_id": "acme__lib__1", "third_party": {"files": []}, "notes": lines}
    assert len(problems(record, FAKE_LINES.get)) == 1
    keyed = {"suite": "synthetic", "notes": {f"{i}" + "k" * 7000: 1 for i in range(6)}}
    (found,) = problems(keyed, lambda _case: None)
    assert found.endswith("chars of text in one record")
