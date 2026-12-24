"""`ddra-serve` leaves the process as soon as the service has returned, without waiting for worker threads."""

import os
import subprocess
import sys
import textwrap
import time
import tomllib
from pathlib import Path

import pytest

from ddra.app import serve

ROOT = Path(__file__).resolve().parents[2]


def test_the_command_is_the_wrapper() -> None:
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    assert scripts["ddra-serve"] == "ddra.app.serve:cli"
    assert scripts["ddra-live"] == "ddra.live.run_pr:cli"


@pytest.mark.parametrize(("given", "code"), [(None, 0), (0, 0), (3, 3), (75, 75), ("bad flag", 1)])
def test_the_exit_code_is_the_one_sys_exit_gives(given: object, code: int, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as left:  # tests/conftest.py: in tests the hard exit is a SystemExit
        serve._leave(given)
    assert left.value.code == code
    assert capsys.readouterr().err == ("bad flag\n" if given == "bad flag" else "")


def test_the_tests_never_reach_the_real_exit() -> None:
    """The real one would end pytest at once with exit code 0: a cut-off run that looks green."""
    assert serve._exit is not os._exit


@pytest.mark.parametrize("command", ["ddra.app.serve", "ddra.live.run_pr"])
@pytest.mark.parametrize(
    ("outcome", "code"),
    [("return 0", 0), ("return 75", 75), ("raise SystemExit(3)", 3), ("raise RuntimeError('a bug')", 1)],
)
def test_a_thread_that_never_ends_does_not_keep_the_process(outcome: str, code: int, command: str) -> None:
    """As in the container: the service returned, and a worker thread (not a daemon) still waits. Python's own exit
    would wait for it; the command must not. What was printed and logged before still comes out."""
    program = textwrap.dedent(f"""
        import importlib, logging, os, sys, threading
        from ddra.app import serve
        command = importlib.import_module({command!r})
        def main():
            logging.basicConfig(stream=sys.stderr, level=logging.INFO)
            threading.Thread(target=threading.Event().wait).start()
            print("printed", flush=False)
            logging.getLogger("x").info("logged")
            {outcome}
        command.main = main
        assert serve._exit is os._exit
        command.cli()
    """)
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, timeout=60)
    assert done.returncode == code, done.stderr
    assert time.monotonic() - started < 30
    assert done.stdout == "printed\n"
    assert "logged" in done.stderr
    assert ("RuntimeError: a bug" in done.stderr) == ("RuntimeError" in outcome)
