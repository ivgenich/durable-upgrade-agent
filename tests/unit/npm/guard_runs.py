"""Run a fixture project under our guard the way the check will, for the live guard tests: the argv and env from
ecosystems.npm.instrument, the key on descriptor 3 through a pipe, then the summariser with `env -i` and cwd `/`,
its stdout read with verification.npm_marker (after our END line, as the check script prints it).

Needs the same cache as reporter_runs.py, and skips the same way.
"""

import os
import secrets
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from ddra.ecosystems.npm import instrument, reporter_argv, test_runner
from ddra.verification import npm_marker, outcomes

REPORTERS = str(reporter_argv.SOURCE_DIR)


@dataclass(frozen=True)
class GuardRun:
    returncode: int
    output: str
    raw: bytes | None  # the report file as the guard left it
    outcomes: dict[str, str] | None  # what the check would read: None is test_report_missing
    results_from_workers: bool | None


def run(work: Path, found: test_runner.Runner, key: str | None = None, settle: float = 0) -> GuardRun:
    """Run `found` in `work` under the guard, then the summariser `settle` seconds later (the check kills the
    tests' leftovers instead; a test can use the wait to show a late write). `key` defaults to a fresh one."""
    key = key or secrets.token_hex(32)
    report = work / "ddra-report" / "npm.json"
    made = instrument.instrument(found, REPORTERS, str(report))
    assert made is not None
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_OPTIONS", "NODE_TEST", "DDRA_"))}
    env |= dict(made.env) | {"CI": "1", "NO_COLOR": "1"}
    env["PATH"] = f"{work / 'node_modules' / '.bin'}{os.pathsep}{env.get('PATH', '')}"
    done = _with_key(made.argv, work, env, key)
    time.sleep(settle)
    nonce = secrets.token_hex(8)
    summary = subprocess.run(
        [shutil.which("node") or "node", *instrument.summary_argv(REPORTERS, str(report))[1:]],
        cwd="/",
        env={},
        input=instrument.summary_input(nonce, key),
        capture_output=True,
        timeout=60,
        check=False,
    )
    _, got = npm_marker.split_output(f"{summary.stdout.decode()}{outcomes.END}{nonce}\n", nonce)
    raw = report.read_bytes() if report.is_file() else None
    workers = got.results_from_workers if got else None
    return GuardRun(done.returncode, done.stdout + done.stderr, raw, got.outcomes if got else None, workers)


def _with_key(argv: tuple[str, ...], work: Path, env: dict[str, str], key: str) -> subprocess.CompletedProcess[str]:
    read, write = os.pipe()
    os.write(write, key.encode() + b"\n")
    os.close(write)
    fd = instrument.KEY_FD
    try:
        return subprocess.run(
            argv,
            cwd=work,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
            pass_fds=(fd,),
            preexec_fn=lambda: os.dup2(read, fd),  # the key goes on descriptor 3, as in the check
        )
    finally:
        os.close(read)
