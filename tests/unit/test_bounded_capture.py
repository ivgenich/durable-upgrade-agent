"""R2-01: docker() keeps only the tail of a command's output, caps what a run may write, and never deadlocks.

No Docker: a fake `docker` on PATH runs its first argument with `sh -c`, so docker()'s own capture is what is
tested. The `_reference` function is the docker() this replaced (`subprocess.run(capture_output=True)`): for
output within the cap both must return the same Completed.
"""

import subprocess
import time
from pathlib import Path

import pytest

from ddra.sandbox import bounded_capture, docker_runner
from ddra.sandbox.docker_runner import Completed, docker


@pytest.fixture(autouse=True)
def fake_docker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "docker"
    script.write_text('#!/bin/sh\nexec sh -c "$1"\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")


def _reference(script: str, limit: int) -> tuple[int, str, str, str]:
    proc = subprocess.run(["sh", "-c", script], capture_output=True, check=False)
    stdout, stderr = proc.stdout.decode(errors="replace"), proc.stderr.decode(errors="replace")
    return proc.returncode, (stdout + stderr)[-limit:], stdout[-limit:], stderr[-limit:]


CASES = {
    "empty": "true",
    "small_both": "echo out; echo err >&2; exit 3",
    "ascii_over_limit": "head -c 20000 /dev/zero | tr '\\0' a; echo END",
    "multibyte_over": (
        "i=0; while [ $i -lt 3000 ]; do printf '\\360\\237\\230\\200x'; i=$((i+1)); done; echo;"
        " printf 'e\\303\\251' >&2"
    ),
    "stderr_big": "head -c 9000 /dev/zero | tr '\\0' b >&2; echo tail-out",
    "invalid_utf8": "printf '\\377\\376abc'; printf '\\300' >&2",
    "split_4_byte_chars": "i=0; while [ $i -lt 5000 ]; do printf '\\360\\237\\230\\200'; i=$((i+1)); done",
}


@pytest.mark.parametrize("limit", [10, 100, 6000])
@pytest.mark.parametrize("name", sorted(CASES))
def test_same_tail_as_the_unbounded_capture(name: str, limit: int) -> None:
    got = docker([CASES[name]], limit=limit)
    assert (got.exit_code, got.output, got.stdout, got.stderr) == _reference(CASES[name], limit)
    assert not got.timed_out
    assert not got.overflowed


def test_more_than_64_kib_on_stdin_does_not_deadlock() -> None:
    got = docker(["wc -c"], stdin=b"x" * 70_000, timeout_s=20)
    assert got.output.strip() == "70000"


def test_a_command_that_ignores_stdin_and_floods_is_stopped() -> None:
    start = time.monotonic()
    got = docker(["head -c 50000000 /dev/zero | tr '\\0' a"], stdin=b"x" * (8 << 20), max_bytes=1 << 20, timeout_s=30)
    assert got.overflowed
    assert got.exit_code == docker_runner.OUTPUT_OVERFLOW
    assert time.monotonic() - start < 15


def test_timeout_keeps_todays_result() -> None:
    got = docker(["sleep 30"], timeout_s=1)
    assert got == Completed(-1, "", got.duration_s, timed_out=True)
    assert got.duration_s < 10


def test_overflow_stops_the_command_and_says_so() -> None:
    budgets: list[float] = []
    start = time.monotonic()
    got = docker(["head -c 67108864 /dev/zero"], max_bytes=1 << 20, on_overflow=budgets.append, timeout_s=30)
    assert time.monotonic() - start < 15
    assert got.overflowed
    assert got.exit_code == 1
    assert not got.timed_out
    assert got.output.endswith(f"ddra: the container wrote more than {1 << 20} bytes of output; it was stopped\n")
    assert len(budgets) == 1
    assert 0 < budgets[0] <= 30


def test_stderr_counts_against_the_cap_too() -> None:
    got = docker(["head -c 5000000 /dev/zero >&2"], max_bytes=1 << 20, timeout_s=30)
    assert got.overflowed
    assert got.exit_code == 1


def test_output_under_the_cap_is_not_an_overflow() -> None:
    got = docker(["head -c 100000 /dev/zero; echo ok"], max_bytes=1 << 20)
    assert got.exit_code == 0
    assert not got.overflowed


def test_a_failing_overflow_hook_never_raises() -> None:
    def boom(_budget: float) -> None:
        raise RuntimeError("daemon gone")

    got = docker(["head -c 5000000 /dev/zero"], max_bytes=1 << 20, on_overflow=boom, timeout_s=30)
    assert got.overflowed


def test_a_descendant_holding_the_pipe_costs_one_shared_grace() -> None:
    # Both streams (and stdin) are held open after the command ends; the joins share one deadline.
    start = time.monotonic()
    got = docker(["(sleep 30 &) ; echo done"], stdin=b"", timeout_s=60)
    took = time.monotonic() - start
    assert got.exit_code == 0
    assert took < bounded_capture.JOIN_GRACE_S + 3


def test_the_tail_buffer_stays_bounded() -> None:
    tail = bounded_capture._Tail(1000)
    peak = 0
    for _ in range(500):
        tail.add(b"y" * bounded_capture.CHUNK)
        peak = max(peak, len(tail._buf))
    assert peak <= 2 * 1000 + bounded_capture.CHUNK
    assert tail.total == 500 * bounded_capture.CHUNK
    assert tail.bytes() == b"y" * 1000


def test_remove_quietly_bounds_its_wait_and_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[float] = []

    def fake(args: list[str], *, timeout_s: float = 120, **_: object) -> Completed:
        seen.append(timeout_s)
        raise OSError("no docker")

    monkeypatch.setattr(docker_runner, "docker", fake)
    docker_runner.remove_quietly("ddra-x", 500)
    docker_runner.remove_quietly("ddra-x", 0)
    assert seen == [docker_runner.OVERFLOW_REMOVE_S, 1.0]


def test_run_caps_output_and_removes_the_container_on_overflow(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake(args: list[str], **kw: object) -> Completed:
        calls.append(args)
        if args[0] == "run":
            assert kw["max_bytes"] == docker_runner.MAX_RUN_OUTPUT_BYTES
            hook = kw["on_overflow"]
            assert callable(hook)
            hook(3.0)
            return Completed(1, "x\nddra: ... it was stopped\n", 0.5, False, overflowed=True)
        return Completed(0, "", 0, False)

    monkeypatch.setattr(docker_runner, "docker", fake)
    spec = docker_runner.RunSpec("ddra-run-1-check", "node:24", (), "true", 30)
    result = docker_runner.run(spec)
    assert calls == [["rm", "-f", "ddra-run-1-check"], calls[1], ["rm", "-f", "ddra-run-1-check"]]
    assert result.exit_code == 1
    assert result.overflowed
    assert not result.timed_out


def test_run_removes_the_container_when_the_cli_was_killed(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake(args: list[str], **_: object) -> Completed:
        calls.append(args)
        return Completed(-9, "", 1.0, False) if args[0] == "run" else Completed(0, "", 0, False)

    monkeypatch.setattr(docker_runner, "docker", fake)
    result = docker_runner.run(docker_runner.RunSpec("ddra-run-1-check", "node:24", (), "true", 30))
    assert calls[-1] == ["rm", "-f", "ddra-run-1-check"]
    assert len(calls) == 3
    assert result.exit_code == -9
