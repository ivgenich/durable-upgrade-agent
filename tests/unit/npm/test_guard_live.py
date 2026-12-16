"""The guard and the summariser on the real runners, honest runs: the step-3 fixtures give the same outcomes with
the guard on and an intact verdict, and the summariser refuses anything but a report signed with the run's key.
The forgeries are in test_guard_live_forgeries.py. Skips like test_reporters_live.py.
"""

import os
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest

from ddra.ecosystems.npm import instrument
from ddra.ecosystems.npm.test_runner import Runner
from ddra.verification import npm_marker, outcomes
from ddra.verification.npm_compare import compare
from ddra.verification.outcomes import INTACT
from tests.unit.npm import guard_runs, reporter_runs
from tests.unit.npm.test_reporters_live import ALWAYS_DROP, DELETED, EXPECTED, KINDS

RUNNER_KEY = outcomes.RUNNER_KEY


def needs(kind: str) -> None:
    reason = reporter_runs.missing(kind)
    if reason is not None:
        pytest.skip(reason)


def fixture_run(kind: str, work: Path, drop: tuple[str, ...] = ()) -> guard_runs.GuardRun:
    project = reporter_runs.project(kind, work, ALWAYS_DROP.get(kind, ()) + drop)
    return guard_runs.run(project, reporter_runs.runner(kind))


@pytest.mark.parametrize("kind", KINDS)
def test_same_outcomes_as_step_3_and_intact(kind: str, tmp_path: Path) -> None:
    needs(kind)
    result = fixture_run(kind, tmp_path / "w")
    assert result.returncode != 0  # the fixture has failing tests; the runner's own exit code is kept
    assert result.outcomes == EXPECTED[kind] | {RUNNER_KEY: INTACT}, result.output[-3000:]
    assert "fails" in result.output  # the runner's usual output still prints


@pytest.mark.parametrize("kind", KINDS)
def test_deleted_file_is_still_a_lost_test(kind: str, tmp_path: Path) -> None:
    needs(kind)
    base = fixture_run(kind, tmp_path / "base").outcomes
    patched = fixture_run(kind, tmp_path / "patched", drop=("test/deleted.test.js",)).outcomes
    assert base is not None
    assert patched is not None
    reasons = dict(compare(base, base, patched))
    assert DELETED in reasons["test_outcome_regressed"]
    assert "test_runner_tampered" not in reasons


def test_a_tampered_head_and_patch_is_a_finding(tmp_path: Path) -> None:
    needs("mocha")
    files = {"test/a.test.js": 'it("ok", () => {});'}
    base = guard_runs.run(reporter_runs.project_with("mocha", tmp_path / "b", files), reporter_runs.runner("mocha"))
    patch = 'it("ok", () => { require("fs").writeSync = () => 0; });'
    patched_dir = reporter_runs.project_with("mocha", tmp_path / "p", {"test/a.test.js": patch})
    patched = guard_runs.run(patched_dir, reporter_runs.runner("mocha"))
    assert base.outcomes is not None
    assert patched.outcomes is not None
    reasons = dict(compare(base.outcomes, base.outcomes, patched.outcomes))
    assert reasons == {"test_runner_tampered": "head + patch: tampered: fs.writeSync"}
    assert compare(patched.outcomes, patched.outcomes, patched.outcomes) == []  # base has the same change


def test_a_report_path_taken_before_the_run_ends_it(tmp_path: Path) -> None:
    needs("mocha")
    work = reporter_runs.project("mocha", tmp_path / "w", ALWAYS_DROP["mocha"])
    (work / "ddra-report").mkdir()
    (work / "ddra-report" / "npm.json").write_text("planted\n")
    result = guard_runs.run(work, reporter_runs.runner("mocha"))
    assert result.returncode == 1
    assert "the report path was taken" in result.output
    assert result.raw == b"planted\n"
    assert result.outcomes is None


def test_a_coverage_wrapper_gets_no_report(tmp_path: Path) -> None:
    """nyc and c8 are refused: a stand-in c8 (its bin path is what the guard checks) starts mocha as a child."""
    needs("mocha")
    work = reporter_runs.project("mocha", tmp_path / "w", ALWAYS_DROP["mocha"])
    fake = tmp_path / "fake" / "node_modules" / "c8" / "bin" / "c8.js"
    fake.parent.mkdir(parents=True)
    fake.write_text(
        'const r = require("child_process").spawnSync(process.argv[2], process.argv.slice(3), {stdio: "inherit"});\n'
        "process.exit(r.status);\n"
    )
    assert instrument.instrument(Runner("mocha", ("c8", "mocha"))) is None
    mocha_run = Runner("mocha", ("node", str(fake), "mocha"))
    result = guard_runs.run(work, mocha_run)
    assert "a coverage wrapper (nyc, c8)" in result.output
    assert result.raw is None
    assert result.outcomes is None


def test_no_key_refuses_the_run(tmp_path: Path) -> None:
    needs("mocha")
    work = reporter_runs.project("mocha", tmp_path / "w", ALWAYS_DROP["mocha"])
    made = instrument.instrument(reporter_runs.runner("mocha"), guard_runs.REPORTERS, str(work / "r" / "npm.json"))
    assert made is not None
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_OPTIONS", "DDRA_"))} | dict(made.env)
    env["PATH"] = f"{work / 'node_modules' / '.bin'}{os.pathsep}{env['PATH']}"
    done = subprocess.run(made.argv, cwd=work, env=env, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 1
    assert "ddra:" in done.stderr
    assert not (work / "r" / "npm.json").exists()


# The summariser on its own: a signed report, then what it must refuse.


def summarise(report: Path, key: str) -> dict[str, str] | None:
    nonce = secrets.token_hex(8)
    argv = instrument.summary_argv(guard_runs.REPORTERS, str(report))
    node = shutil.which("node") or "node"
    stdin = instrument.summary_input(nonce, key)
    done = subprocess.run([node, *argv[1:]], cwd="/", env={}, input=stdin, capture_output=True, timeout=30, check=True)
    out = done.stdout.decode()
    assert out.count("\n") == 1
    found = npm_marker.split_output(out + outcomes.END + nonce, nonce)[1]
    return found.outcomes if found else None


@pytest.fixture
def signed(tmp_path: Path) -> tuple[Path, str]:
    """A report the guard wrote on a real run, and its key."""
    needs("node_test")
    key = secrets.token_hex(32)
    work = reporter_runs.project_with("node_test", tmp_path / "w", {"test/a.test.js": NODE_OK})
    guard_runs.run(work, reporter_runs.runner("node_test"), key=key)
    return work / "ddra-report" / "npm.json", key


NODE_OK = 'require("node:test").test("ok", () => {});'


def test_summary_reads_a_signed_report(signed: tuple[Path, str]) -> None:
    report, key = signed
    assert summarise(report, key) == {"test/a.test.js::ok": "passed", RUNNER_KEY: INTACT}


def test_summary_refuses_another_key(signed: tuple[Path, str]) -> None:
    report, _ = signed
    assert summarise(report, secrets.token_hex(32)) is None


def test_summary_refuses_a_changed_body(signed: tuple[Path, str]) -> None:
    report, key = signed
    report.write_bytes(report.read_bytes().replace(b'"passed"', b'"failed"'))
    assert summarise(report, key) is None


def test_summary_refuses_a_link(signed: tuple[Path, str], tmp_path: Path) -> None:
    report, key = signed
    link = tmp_path / "link.json"
    link.symlink_to(report)
    assert summarise(link, key) is None


def test_summary_refuses_a_fifo_without_waiting(tmp_path: Path) -> None:
    needs("node_test")
    fifo = tmp_path / "npm.json"
    os.mkfifo(fifo)
    assert summarise(fifo, secrets.token_hex(32)) is None


def test_summary_refuses_a_huge_file(tmp_path: Path) -> None:
    needs("node_test")
    big = tmp_path / "npm.json"
    with big.open("wb") as f:
        f.truncate(17 * 1024 * 1024)
    assert summarise(big, secrets.token_hex(32)) is None


def test_summary_without_a_report_says_none(tmp_path: Path) -> None:
    needs("node_test")
    assert summarise(tmp_path / "absent.json", secrets.token_hex(32)) is None


@pytest.mark.parametrize(("kind", "script"), [("jest", "jest --forceExit"), ("mocha", "mocha --exit")])
def test_force_exit_flags_still_get_a_signed_report(kind: str, script: str, tmp_path: Path) -> None:
    """The guard signs when the runner's own run is done, before these flags end the process."""
    needs(kind)
    work = reporter_runs.project(kind, tmp_path / "w", ALWAYS_DROP.get(kind, ()))
    result = guard_runs.run(work, reporter_runs.runner(kind, script))
    assert result.outcomes == EXPECTED[kind] | {RUNNER_KEY: INTACT}, result.output[-3000:]


@pytest.mark.parametrize(
    ("kind", "script", "workers"),
    [("jest", None, True), ("jest", "jest -i", False), ("mocha", None, False), ("vitest", None, True),
     ("node_test", None, True)],
)  # fmt: skip
def test_the_report_says_where_results_were_made(kind: str, script: str | None, workers: bool, tmp_path: Path) -> None:
    needs(kind)
    work = reporter_runs.project(kind, tmp_path / "w", ALWAYS_DROP.get(kind, ()))
    result = guard_runs.run(work, reporter_runs.runner(kind, script))
    assert result.outcomes is not None
    assert result.results_from_workers is workers
