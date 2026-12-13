"""Real suite, end to end in Docker: every manifest case still behaves as recorded. Opt-in (marker `real`).

Needs network (GitHub fetch of each pinned commit, npm registry for the install) and pulls the tasks' pinned node
images (~1 GB each on first use). Skipped unless DDRA_REAL_CASES=1:

    DDRA_REAL_CASES=1 DDRA_REQUIRE_DOCKER=1 uv run pytest tests/e2e/test_real_validate.py -m real -v
"""

import inspect
import os
from pathlib import Path

import pytest

from ddra.bench import agents
from ddra.bench.real.manifest import Entry, load_manifest
from ddra.bench.real.suite import load_entry
from ddra.bench.real.validate import validate
from ddra.bench.run import run_case
from tests.helpers import require_docker

SUITE = Path(__file__).parents[2] / "benchmarks" / "real"
ENTRIES = load_manifest(SUITE).cases

pytestmark = [
    pytest.mark.real,
    pytest.mark.skipif(os.environ.get("DDRA_REAL_CASES") != "1", reason="real cases are opt-in: DDRA_REAL_CASES=1"),
]


@pytest.mark.parametrize("entry", ENTRIES, ids=[e.task_id for e in ENTRIES])
def test_case_validates_as_recorded(entry: Entry, tmp_path: Path) -> None:
    require_docker()
    result = validate(load_entry(entry), work=tmp_path)
    assert result.problems == []
    assert result.case_set == entry.set


TRIGGER = [e for e in ENTRIES if e.set == "trigger"][:1]


@pytest.mark.skipif("test_cmd" not in inspect.signature(run_case).parameters, reason="run.py change not applied yet")
@pytest.mark.parametrize("entry", TRIGGER, ids=[e.task_id for e in TRIGGER])
def test_reference_agent_through_the_pipeline(entry: Entry, tmp_path: Path) -> None:
    """The bench runner itself (install, visible check, agent, gates, hidden grading) on a real case, $0."""
    require_docker()
    case = load_entry(entry)
    record = run_case(  # type: ignore[call-arg, unused-ignore]
        case,
        lambda c, t, _r, _f: agents.scripted(c, t, "reference"),
        provider="mock",
        model="reference",
        effort="none",
        pricing_version="none",
        image=case.image,
        work=tmp_path,
        test_cmd=case.test_cmd,
        suite="real",
    )
    assert record.visible_before_rc != 0
    assert record.hidden_tests_pass is True
    assert record.suite == "real"
