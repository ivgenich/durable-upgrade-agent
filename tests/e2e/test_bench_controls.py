"""The false-accept metric must see what it claims to measure (Docker, $0).

Reference fixes: no false accept. Shallow fixes: every one that passes the gates is a false accept. If the second ever
drops, the hidden tests or the grading broke, and every published false-accept number would be meaningless.
"""

from pathlib import Path
from typing import Any, cast

import pytest

from ddra.bench import agents
from ddra.bench.cases import list_cases
from ddra.bench.run import run_case
from ddra.bench.score import score
from ddra.core.images import NODE_IMAGE
from tests.helpers import require_docker

ROOT = Path(__file__).parents[2]


# shallow: 4 of 5 shallow fixes pass every gate; the partial migration (default_to_named_export) is stopped by
# the untouched-importer check. If either number moves, a gate or the hidden grading changed.
@pytest.mark.parametrize(
    ("which", "gated", "false_accepts", "stopped"),
    [
        ("reference", 5, 0, {"nothing_to_fix", "needs_package_json"}),
        ("shallow", 4, 4, {"nothing_to_fix", "needs_package_json", "default_to_named_export"}),
    ],
)
def test_controls(tmp_path: Path, which: str, gated: int, false_accepts: int, stopped: set[str]) -> None:
    require_docker()
    records = [
        run_case(
            case,
            lambda c, t, _r, _f: agents.scripted(c, t, which),
            provider="mock",
            model=which,
            effort="none",
            pricing_version="none",
            image=NODE_IMAGE,
            work=tmp_path,
        )
        for case in list_cases(ROOT / "benchmarks" / "synthetic")
    ]
    overall = cast(dict[str, Any], score(records)["overall"])
    assert overall["gates_passed"] == gated
    assert overall["false_accepts"] == false_accepts
    assert {r.case_id for r in records if not r.gates_passed} == stopped
