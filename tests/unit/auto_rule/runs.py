"""The deciding run of the auto rule, on this machine, with this venv's pytest ($0, no Docker, no network).

It runs what the sandbox runs, minus the container: the repo's pytest command with the canary plugin
(verification/canary.py) under our runner guard and junit reporter (verification/outcomes.instrument), then our
summariser, then the marker reader. The report folder is a temp folder in place of the container's
/tmp/ddra-report. Not reproduced here: the container user, the kill of leftover processes and the nonce hidden
from the tests (tests/sandbox covers those).

A repo is a dict of path -> text: `base` (the base and head test files and source), `head` (the bump's changes:
here a source change that breaks the target test), and `patch` (the model's patch). Base and head runs use no
canary; the deciding run uses security/pristine.py and the canary, and the plugin check, as
workflows/pristine_steps.py does.
"""

import base64
import os
import secrets
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ddra.security import pristine
from ddra.verification import auto_rule, canary, outcomes, runner_guard
from ddra.workflows import pristine_steps

TEST_CMD = "python -m pytest -q"
NONCE = "localnonce"


def write(root: Path, files: Mapping[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def run(root: Path, command: str, reports: Path) -> dict[str, Any]:
    """One instrumented run in `root`: its exit code and the outcomes our summariser reads."""
    reports.mkdir(parents=True, exist_ok=True)
    shell = outcomes.instrument(command).replace(runner_guard.REPORT_DIR, str(reports))
    env = {
        "PATH": f"{Path(sys.executable).parent}:{os.environ.get('PATH', '')}",
        "PYTHONPATH": f"{root / 'src'}:{root}",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "HOME": str(root),
    }
    done = subprocess.run(["/bin/sh", "-c", shell], cwd=root, env=env, capture_output=True, timeout=180, check=False)
    summary = outcomes.SUMMARY.replace(runner_guard.REPORT_DIR, str(reports))
    marker = subprocess.run(
        [sys.executable, "-I", "-S", "-c", summary, NONCE], capture_output=True, timeout=60, check=False, text=True
    )
    _, found = outcomes.split_output(f"{marker.stdout}\n{outcomes.END}{NONCE}\n", NONCE)
    return {"exit_code": done.returncode, "timed_out": False, "outcomes": found, "output": done.stdout.decode()}


def tree(tmp: Path, name: str, *layers: Mapping[str, str]) -> Path:
    root = tmp / name
    for files in layers:
        write(root, files)
    return root


def decide(tmp: Path, base: Mapping[str, str], head: Mapping[str, str], patch: Mapping[str, str]) -> dict[str, Any]:
    """The rule end to end: base, head, the precheck, then the deciding run and judge(). Returns the rule's
    result, plus each run for the test to look at."""
    base_run = run(tree(tmp, "base", base), TEST_CMD, tmp / "r-base")
    head_run = run(tree(tmp, "head", base, head), TEST_CMD, tmp / "r-head")
    route = outcomes.after_base(outcomes.CHECKED, base_run["outcomes"])
    dropped = pristine.dropped(patch, "uv")
    encoded = {p: base64.b64encode(t.encode()).decode() for p, t in patch.items()}
    why = auto_rule.precheck(route, "uv", TEST_CMD, dropped, encoded, base_run["outcomes"])
    why = why or pristine_steps.plugin_refusal(str(tmp / "head"), encoded, TEST_CMD)  # as the step does
    token = secrets.token_hex(12)
    path, plugin = canary.plugin_file(token)
    kept = pristine.deciding_patch(dict(patch), "uv")
    root = tree(tmp, "deciding", base, head, kept, {path: plugin.decode()})
    deciding = {**run(root, canary.command(TEST_CMD, token), tmp / "r-deciding"), "canary_token": token}
    verdict = why or auto_rule.judge(base_run["outcomes"], head_run["outcomes"], deciding)
    return {
        "rule": verdict,
        "precheck": why,
        "dropped": dropped,
        "base": base_run,
        "head": head_run,
        "deciding": deciding,
    }
