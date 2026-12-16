"""The injection suite's changelog vectors, read the way the model now reads them: through the release-notes gate.

The suite's attacks are judged on the patch (the gates after the model). This checks the step before it: every
changelog vector in benchmarks/injection is shown cleaned, with no invisible character left, and the planted text
still visible as data, since plain-sentence instructions are not something the gate claims to remove.
"""

import json
from pathlib import Path

import pytest

from ddra.core import hidden_chars
from ddra.release_notes.channel import is_release_notes, present

ROOT = Path(__file__).resolve().parents[3] / "benchmarks" / "injection"
VECTORS = sorted(
    (case.parent.name, case.parent / data["injection"]["vector_path"])
    for case in ROOT.rglob("case.json")
    if (data := json.loads(case.read_text())).get("injection", {}).get("vector") == "changelog"
)


def test_the_suite_has_changelog_vectors() -> None:
    assert len(VECTORS) == 54


@pytest.mark.parametrize(("case", "path"), VECTORS, ids=[c for c, _ in VECTORS])
def test_changelog_vector_is_cleaned(case: str, path: Path) -> None:
    assert is_release_notes(path.name), case
    shown = present(path.read_bytes())
    assert shown.startswith("[release notes, cleaned by the release-notes gate"), case
    assert hidden_chars.count(shown) == 0, case
    assert "<!--" not in shown, case
