"""The hand-over comment says when a limit of the npm config search closed every JS and TS file to the agent."""

import json
from pathlib import Path

import pytest

from ddra.ecosystems.npm import config_lookup
from ddra.workflows.handover_steps import search_note


def checkout(root: Path, package: str) -> str:
    (root / "src").mkdir()
    (root / "package.json").write_text(package)
    (root / "src/a.js").write_text("")
    return str(root)


@pytest.mark.parametrize(
    "reason", ["protected_edit_attempted", "agent_made_no_change", "agent_budget", "daily_cap", "still_failing"]
)
def test_the_note_names_the_limit(tmp_path: Path, reason: str) -> None:
    deep = json.dumps({"jest": 0}).replace("0", "[" * 300 + "]" * 300)
    assert search_note(checkout(tmp_path, deep), reason) == (
        "The agent could not change any JS or TS file: the test-runner configs on the base branch nest deeper than"
        " ddra reads."
    )


def test_no_note_without_a_limit_or_for_another_ending(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    head = checkout(tmp_path, "{}")
    assert search_note(head, "protected_edit_attempted") == ""
    assert search_note(str(tmp_path / "gone"), "protected_edit_attempted") == ""
    monkeypatch.setattr(config_lookup, "MAX_TOTAL_BYTES", 0)
    assert search_note(head, "ci_failed") == ""
