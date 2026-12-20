"""Linux units: every unit that runs a ddra tool turns env files off (DDRA_ENV_FILES=none, core/config.py). The
`ddra` user owns its working folder and home, so a .env there could otherwise change the tool's settings."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UNITS = sorted((ROOT / "deploy" / "linux" / "systemd").glob("*.service"))
DOC = (ROOT / "docs" / "LINUX.md").read_text()


def test_every_unit_that_runs_a_ddra_tool_turns_env_files_off() -> None:
    ours = [u for u in UNITS if re.search(r"^ExecStart=/opt/ddra/\.venv/bin/ddra-", u.read_text(), re.M)]
    assert {u.name for u in ours} >= {"ddra-serve.service", "ddra-alert.service", "ddra-prune.service"}
    for unit in ours:
        assert "\nEnvironment=DDRA_ENV_FILES=none\n" in unit.read_text(), unit.name


def test_every_systemd_run_of_a_ddra_tool_in_the_linux_guide_turns_env_files_off() -> None:
    runs = re.findall(r"systemd-run [^`]*?/opt/ddra/\.venv/bin/ddra-\S+", DOC)
    assert len(runs) >= 2
    for run in runs:
        assert "-p Environment=DDRA_ENV_FILES=none" in run, run
