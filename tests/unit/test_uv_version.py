"""Every setup-uv step says which uv it installs. Without a version, CI takes the newest uv of the day."""

import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
# `latest-known` is the newest uv whose checksum is in the action itself, so it changes only when the action's commit
# SHA does (a Dependabot PR). `latest` and a range change by themselves.
FIXED = re.compile(r"^ +version: [\"']?(latest-known|\d+\.\d+\.\d+)[\"']?(?: +#.*)?$", re.MULTILINE)


def test_every_setup_uv_step_has_a_fixed_version() -> None:
    steps = [
        (f"{path.name}: {step.splitlines()[0]}", step)
        for path in sorted(WORKFLOWS.glob("*.y*ml"))
        for step in re.split(r"^ +- (?=\w+:)", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
        if re.search(r"^(?: *)uses: astral-sh/setup-uv@", step, re.MULTILINE)
    ]
    assert steps
    assert [where for where, step in steps if not FIXED.search(step)] == []
