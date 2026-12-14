"""Committed records under results/ hold no third-party content (CI runs this with the unit tests).

A real case's files are upstream code: its records name them by hash (bench.fingerprint) and never embed them. Two
rules catch a regression: the known content field (`patch_b64`) is empty in every real-suite record, and no string
anywhere in a committed JSON file is long enough to be a file body (our own synthetic patches and the model diffs
are far below the limit; the smallest upstream file the reference runs used to embed was 562 bytes, but most were
5 to 46 KB, and a small one still fails the first rule).
"""

import base64
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

RESULTS = Path(__file__).parents[2] / "results"
MAX_STRING = 8 * 1024  # longest string in any committed JSON; today's longest (a model diff) is about 2 KB
MAX_EMBEDDED_FILE = 4 * 1024  # a `patch_b64` file body in our own (synthetic, injection) records


def _strings(value: object, where: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(v, f"{where}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(v, f"{where}[{i}]")
    elif isinstance(value, str):
        yield where, value


def problems(doc: object) -> list[str]:
    found = [f"{where}: {len(s)} chars" for where, s in _strings(doc, "$") if len(s) > MAX_STRING]
    if not isinstance(doc, dict):
        return found
    files = doc.get("patch_b64") or {}
    if doc.get("suite") == "real" and files:
        found.append(f"patch_b64 holds {len(files)} upstream file(s) in a real-suite record")
    for path, body in files.items() if isinstance(files, dict) else ():
        if len(base64.b64decode(body)) > MAX_EMBEDDED_FILE:
            found.append(f"patch_b64[{path}] embeds a file over {MAX_EMBEDDED_FILE} bytes")
    transcribed = doc.get("source") == "spike-transcription"  # copied by hand from the spike: never had a patch
    if doc.get("suite") == "real" and doc.get("edited_files") and not doc.get("third_party") and not transcribed:
        found.append("a real-suite record with edits but no third_party fingerprint")
    return found


JSON_FILES = sorted(RESULTS.rglob("*.json"))


@pytest.mark.parametrize("path", JSON_FILES, ids=[p.relative_to(RESULTS).as_posix() for p in JSON_FILES])
def test_committed_results_hold_no_third_party_content(path: Path) -> None:
    assert problems(json.loads(path.read_text(encoding="utf-8"))) == []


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
