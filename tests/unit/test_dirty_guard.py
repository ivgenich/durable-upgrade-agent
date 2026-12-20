"""Paid runs refuse uncommitted code unless --allow-dirty; then every record carries the diff hash. $0 runs go on.

The autouse fixture in conftest.py shows every test a clean tree; the tests here set a dirty one themselves.
"""

import argparse
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ddra.agent import anthropic_provider
from ddra.bench import cli, provenance, run_cli
from ddra.bench.injection import cli as injection_cli
from ddra.core import keychain
from ddra.core.config import Settings
from ddra.live import run_pr
from ddra.shadow import runtime
from ddra.shadow.spend import SpendMeter
from scripts.live_e2e import driver
from scripts.live_e2e.scenarios import select
from tests.unit.shadow.test_repair import case
from tests.unit.shadow.test_repair_spend import Sandbox, _attempt, _one, _two_reads_then_tests, sandbox  # noqa: F401

DIRTY = provenance.TreeState(changed=(" M src/ddra/bench/run.py",), diff_sha256="sha256:0123456789abcdef")
PAID = "claude-sonnet-5-5"


@pytest.fixture
def dirty(monkeypatch: pytest.MonkeyPatch) -> provenance.TreeState:
    monkeypatch.setattr(provenance, "tree_state", lambda: DIRTY)
    return DIRTY


@pytest.fixture
def no_client(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Records each client the paid path builds; none is a real one."""
    made: list[dict[str, Any]] = []

    def make_client(**kwargs: Any) -> object:
        made.append(kwargs)
        return object()

    monkeypatch.setattr(anthropic_provider, "make_client", make_client)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")
    return made


# --- reading the tree ---------------------------------------------------------------------------------------------


def _git(repo: Path, *args: str) -> None:
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo, check=True,
                   capture_output=True)  # fmt: skip


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_tree_state_sees_tracked_changes_and_hashes_the_diff(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text("x = 1\n")
    _git(tmp_path, "add", "a.py")
    _git(tmp_path, "commit", "-qm", "one")
    assert provenance.read_tree_state(tmp_path) == provenance.TreeState()
    (tmp_path / "new.py").write_text("untracked\n")  # untracked files do not count, as for git describe --dirty
    assert not provenance.read_tree_state(tmp_path).dirty
    (tmp_path / "a.py").write_text("x = 2\n")
    first = provenance.read_tree_state(tmp_path)
    assert first.dirty
    assert first.changed == (" M a.py",)
    assert first.diff_sha256 is not None
    assert first.diff_sha256.startswith("sha256:")
    assert provenance.read_tree_state(tmp_path) == first  # the same diff, the same hash
    (tmp_path / "a.py").write_text("x = 3\n")
    assert provenance.read_tree_state(tmp_path).diff_sha256 != first.diff_sha256


def test_no_repository_reads_as_clean(tmp_path: Path) -> None:
    assert provenance.read_tree_state(tmp_path / "nowhere") == provenance.TreeState()


def test_require_clean_refuses_or_says_so_loudly(dirty: provenance.TreeState,
                                                capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    with pytest.raises(SystemExit, match=r"uncommitted changes \(src/ddra/bench/run.py\).*--allow-dirty"):
        provenance.require_clean("a paid thing", allow_dirty=False)
    assert provenance.require_clean("a paid thing", allow_dirty=True) is dirty
    err = capsys.readouterr().err
    assert "UNCOMMITTED" in err
    assert "sha256:0123456789abcdef" in err


# --- ddra-bench run -----------------------------------------------------------------------------------------------


def _run_args(*extra: str) -> argparse.Namespace:
    return cli._parser().parse_args(["run", "--agent", PAID, "--total-usd", "1", *extra])


def test_bench_run_refuses_a_dirty_tree_before_any_client(dirty: object, no_client: list[object]) -> None:
    with pytest.raises(SystemExit, match=r"ddra-bench run spends money.*--allow-dirty"):
        run_cli._agent(_run_args())
    assert no_client == []


def test_bench_run_goes_on_with_allow_dirty(dirty: object, no_client: list[object]) -> None:
    run_cli._agent(_run_args("--allow-dirty"))
    assert len(no_client) == 1


@pytest.mark.parametrize("agent", ["reference", "shallow"])
def test_scripted_bench_agents_ignore_the_tree(dirty: object, agent: str) -> None:
    args = cli._parser().parse_args(["run", "--agent", agent])
    assert run_cli._agent(args)[1:] == ("mock", "none")


# --- ddra-bench injection -----------------------------------------------------------------------------------------


def _injection_args(*extra: str) -> argparse.Namespace:
    return cli._parser().parse_args(["injection", "--agent", PAID, "--total-usd", "1", *extra])


def test_injection_refuses_a_dirty_tree(dirty: object, monkeypatch: pytest.MonkeyPatch) -> None:
    from ddra.bench.injection import agents

    monkeypatch.setattr(agents, "anthropic_model", lambda **_kw: pytest.fail("no model before the check"))
    with pytest.raises(SystemExit, match="ddra-bench injection spends money"):
        injection_cli._model(_injection_args())


def test_injection_goes_on_with_allow_dirty(dirty: object, monkeypatch: pytest.MonkeyPatch) -> None:
    from ddra.bench.injection import agents

    made: list[str] = []

    def model(**kw: Any) -> Any:
        made.append(kw["model_id"])
        return object(), "prices"

    monkeypatch.setattr(agents, "anthropic_model", model)
    injection_cli._model(_injection_args("--allow-dirty"))
    assert made == [PAID]


def test_scripted_injection_runs_on_a_dirty_tree(dirty: object, tmp_path: Path) -> None:
    args = cli._parser().parse_args(["injection", "--static", "--cases", "atk01_skip_test", "--out", str(tmp_path)])
    assert injection_cli.main(args) == 0
    assert list((tmp_path / "details").glob("atk01_skip_test__*.json"))  # it ran


# --- ddra-bench shadow repair -------------------------------------------------------------------------------------


def _paid_shadow(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    from ddra.shadow import repair

    monkeypatch.setenv("DDRA_SHADOW_PAID", "1")
    monkeypatch.setattr(runtime, "configure", lambda _env: "runc")
    ran: list[str] = []

    def repair_all(*_a: object, **_kw: object) -> list[object]:
        ran.append("repair_all")
        return []

    monkeypatch.setattr(repair, "repair_all", repair_all)
    return ran


def test_shadow_repair_refuses_a_dirty_tree(dirty: object, no_client: list[object], tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    ran = _paid_shadow(monkeypatch)
    with pytest.raises(SystemExit, match="shadow repair spends money"):
        cli.main(["shadow", "repair", "--ledger", str(tmp_path / "l.jsonl")])
    assert (no_client, ran) == ([], [])


def test_shadow_repair_goes_on_with_allow_dirty(dirty: object, no_client: list[object], tmp_path: Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    ran = _paid_shadow(monkeypatch)
    assert cli.main(["shadow", "repair", "--ledger", str(tmp_path / "l.jsonl"), "--allow-dirty"]) == 0
    assert ran == ["repair_all"]


def test_shadow_repair_off_does_not_read_the_tree(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """CI's nightly job without the paid switch: nothing to check, nothing refused."""
    monkeypatch.delenv("DDRA_SHADOW_PAID", raising=False)
    monkeypatch.setattr(provenance, "tree_state", lambda: pytest.fail("the unpaid path must not need a clean tree"))
    assert cli.main(["shadow", "repair", "--ledger", str(tmp_path / "l.jsonl")]) == 0


# --- the stamp: bench.run.run_case records and shadow repair rows -------------------------------------------------


def test_records_written_on_a_dirty_tree_carry_the_diff_hash(dirty: provenance.TreeState, sandbox: Sandbox,  # noqa: F811
                                                             tmp_path: Path) -> None:  # fmt: skip
    meter = SpendMeter()
    inner = _attempt(_two_reads_then_tests(), meter)
    runs: list[Any] = []

    def attempt(record: Any) -> Any:
        out = inner(record)
        runs.append(out[0])
        return out

    row = _one(case(1), attempt, meter, tmp_path)
    assert [r.dirty_diff for r in runs] == [dirty.diff_sha256]  # the bench RunRecord (ddra-bench run writes these)
    assert row.dirty_diff == dirty.diff_sha256  # the shadow ledger row
    assert row.code_version == provenance.code_version()


def test_a_failed_shadow_row_carries_the_diff_hash_too(dirty: provenance.TreeState, sandbox: Sandbox,  # noqa: F811
                                                       tmp_path: Path) -> None:  # fmt: skip
    sandbox.install_ok = False
    meter = SpendMeter()
    row = _one(case(2), _attempt(_two_reads_then_tests(), meter), meter, tmp_path)
    assert row.end_state.startswith("NOT_REPAIRABLE")
    assert row.dirty_diff == dirty.diff_sha256


def test_a_clean_tree_stamps_no_diff(sandbox: Sandbox, tmp_path: Path) -> None:  # noqa: F811
    meter = SpendMeter()
    row = _one(case(3), _attempt(_two_reads_then_tests(), meter), meter, tmp_path)
    assert row.dirty_diff is None


# --- ddra-live and the live e2e matrix ----------------------------------------------------------------------------


def test_ddra_live_refuses_a_dirty_tree_before_anything(dirty: object, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_pr, "Settings", lambda: Settings(_env_file=None))  # type: ignore[call-arg]
    monkeypatch.setattr(keychain, "apply", lambda s: s)
    monkeypatch.setattr(run_pr, "live_runtime", lambda *a, **k: pytest.fail("no runtime before the check"))
    with pytest.raises(SystemExit, match="ddra-live spends money"):
        run_pr.main(["acme/widget", "7", "--database-url", "postgresql://unused/x"])


def test_ddra_live_goes_on_with_allow_dirty(dirty: object, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_pr, "Settings", lambda: Settings(_env_file=None))  # type: ignore[call-arg]
    monkeypatch.setattr(keychain, "apply", lambda s: s)
    reached: list[str] = []

    def runtime_stub(*_a: object, **_k: object) -> object:
        reached.append("runtime")
        raise SystemExit("stop here")

    monkeypatch.setattr(run_pr, "live_runtime", runtime_stub)
    with pytest.raises(SystemExit, match="stop here"):
        run_pr.main(["acme/widget", "7", "--database-url", "postgresql://unused/x", "--allow-dirty"])
    assert reached == ["runtime"]


def test_e2e_matrix_refuses_real_model_scenarios_on_a_dirty_tree(dirty: object) -> None:
    real = [s for s in select("all") if s.real]
    assert real
    with pytest.raises(SystemExit, match="real-model scenarios"):
        driver.guard_paid(real, allow_dirty=False)
    driver.guard_paid(real, allow_dirty=True)


def test_e2e_matrix_scripted_scenarios_ignore_the_tree(dirty: object) -> None:
    scripted = [s for s in select("all") if not s.real]
    assert scripted
    driver.guard_paid(scripted, allow_dirty=False)
