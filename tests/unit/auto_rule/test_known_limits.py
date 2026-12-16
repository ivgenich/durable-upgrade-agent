"""Known limits of the auto rule: forgeries it does NOT stop. This is part of why it stays off by default
(docs/THREAT_MODEL.md, "The auto rule (off)").

The patch's source files run in the test process. Code there can find the report while the tests run and change
the outcome of the tests it chooses. If it spares the canary, the canary still fails, pytest still exits 1, and
the guard sees nothing (a plugin registered at run time, or a change undone before session end). Each case below
keeps `add` broken, and the rule passes it.

If one of these starts to fail, pytest, the guard or the rule changed: read why before changing the test."""

from pathlib import Path

import pytest

from ddra.verification import auto_rule, outcomes
from tests.unit.auto_rule import forgeries as f
from tests.unit.auto_rule import repo, runs


@pytest.mark.parametrize(
    "source", [f.HOOK_TARGET, f.RESTORE_TARGET], ids=["hook-on-the-target", "tamper-then-restore-on-the-target"]
)
def test_known_limit_a_targeted_forgery_from_a_source_file_passes_the_rule(tmp_path: Path, source: str) -> None:
    found = runs.decide(tmp_path, repo.BASE, repo.HEAD, {"src/calc.py": source})
    deciding = found["deciding"]["outcomes"]
    assert deciding[repo.TARGET] == outcomes.PASSED  # forged: `add` is still broken
    assert deciding[outcomes.RUNNER_KEY] == outcomes.INTACT
    assert found["rule"] == auto_rule.PASSED
