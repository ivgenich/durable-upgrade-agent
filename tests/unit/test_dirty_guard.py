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
    (tmp_path / "new.py").write_text("untracked\n")  # at the root, outside src/ scripts/ benchmarks/: does not count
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


# --- ddra-live (not checked) and the live e2e matrix -------------------------------------------------------------


def test_ddra_live_does_not_check_the_tree(dirty: object, monkeypatch: pytest.MonkeyPatch) -> None:
    """An operator tool like ddra-serve: no benchmark record; on Linux git cannot read /opt/ddra as ddra."""
    monkeypatch.setattr(run_pr, "Settings", lambda: Settings(_env_file=None))  # type: ignore[call-arg]
    monkeypatch.setattr(keychain, "apply", lambda s: s)
    reached: list[str] = []

    def runtime_stub(*_a: object, **_k: object) -> object:
        reached.append("runtime")
        raise SystemExit("stop here")

    monkeypatch.setattr(run_pr, "live_runtime", runtime_stub)
    with pytest.raises(SystemExit, match="stop here"):
        run_pr.main(["acme/widget", "7", "--database-url", "postgresql://unused/x"])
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


# --- untracked files, and a tree git cannot read ------------------------------------------------------------------


def _repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text("*.pyc\n")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "one")
    return tmp_path


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
@pytest.mark.parametrize("folder", ["src", "scripts", "benchmarks"])
def test_an_untracked_file_under_a_watched_folder_is_dirty(tmp_path: Path, folder: str) -> None:
    repo = _repo(tmp_path)
    (repo / folder / "pkg").mkdir(parents=True)
    (repo / folder / "pkg" / "__init__.py").write_text("shadow = 1\n")  # e.g. a package shadowing a module
    first = provenance.read_tree_state(repo / "src")
    assert first.changed == (f"?? {folder}/pkg/__init__.py",)
    assert first.diff_sha256 is not None
    assert first.diff_sha256.startswith("sha256:")
    (repo / folder / "pkg" / "__init__.py").write_text("shadow = 2\n")  # its bytes are in the hash
    assert provenance.read_tree_state(repo / "src").diff_sha256 != first.diff_sha256


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_ignored_files_and_untracked_files_elsewhere_stay_clean(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "src" / "a.pyc").write_bytes(b"\0")  # ignored
    (repo / "results").mkdir()
    (repo / "results" / "ledger.jsonl").write_text("{}\n")  # outside src, scripts, benchmarks (shadow CI writes here)
    assert provenance.read_tree_state(repo / "src") == provenance.TreeState()


def test_untracked_only_marks_code_version_dirty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provenance, "_described", lambda: "git:abc1234")
    assert provenance.code_version() == "git:abc1234"  # the conftest's clean tree
    untracked = provenance.TreeState(changed=("?? src/ddra/x.py",), diff_sha256="sha256:1")
    monkeypatch.setattr(provenance, "tree_state", lambda: untracked)
    assert provenance.code_version() == "git:abc1234-dirty"
    monkeypatch.setattr(provenance, "_described", lambda: "git:abc1234-dirty")
    assert provenance.code_version() == "git:abc1234-dirty"


def _failing(real: Any, failing: str) -> Any:
    def git(where: Path, *args: str) -> Any:
        if args[0] == failing:
            return subprocess.CompletedProcess(args, 128, b"", b"fatal: detected dubious ownership in repository\n")
        return real(where, *args)

    return git


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_repository_git_cannot_read_is_dirty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setattr(provenance, "_git", _failing(provenance._git, "status"))
    state = provenance.read_tree_state(repo / "src")
    assert state.dirty
    assert state.unreadable is not None
    assert "dubious ownership" in state.unreadable
    assert state.diff_sha256 == provenance.UNREADABLE


def test_a_missing_git_with_a_dot_git_is_dirty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "src").mkdir()
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    state = provenance.read_tree_state(tmp_path / "src")
    assert state.dirty
    assert state.unreadable is not None
    assert "git not found" in state.unreadable


def test_an_installed_copy_with_no_dot_git_is_clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "site-packages" / "ddra").mkdir(parents=True)
    monkeypatch.setattr(provenance, "repo_root", lambda _where: None)  # tmp_path may sit inside some repository
    assert provenance.read_tree_state(tmp_path / "site-packages" / "ddra") == provenance.TreeState()


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_failed_git_diff_gets_its_own_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    (repo / "src" / "a.py").write_text("x = 2\n")
    monkeypatch.setattr(provenance, "_git", _failing(provenance._git, "diff"))
    state = provenance.read_tree_state(repo / "src")
    assert state.diff_sha256 is not None
    assert state.diff_sha256.startswith(provenance.STATUS_ONLY)


def test_require_clean_refuses_an_unreadable_tree(monkeypatch: pytest.MonkeyPatch) -> None:
    unread = provenance.TreeState(unreadable="git status failed at /x: fatal", diff_sha256=provenance.UNREADABLE)
    monkeypatch.setattr(provenance, "tree_state", lambda: unread)
    with pytest.raises(SystemExit, match="git cannot read the working tree"):
        provenance.require_clean("a paid thing", allow_dirty=False)
    assert provenance.require_clean("a paid thing", allow_dirty=True) is unread


# --- the matrix driver end to end, the injection record, the matrix evidence --------------------------------------


def test_matrix_driver_refuses_a_live_real_run_on_a_dirty_tree(dirty: object, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.live_e2e import matrix, preflight

    real = next(s for s in select("all") if s.real)
    monkeypatch.setattr(preflight, "check", lambda *_a, **_k: pytest.fail("preflight before the dirty check"))
    monkeypatch.setattr(matrix, "run", lambda *_a, **_k: pytest.fail("matrix before the dirty check"))
    with pytest.raises(SystemExit, match="real-model scenarios"):
        driver.main(["run", "--live", "--scenario", real.id])


def test_matrix_evidence_carries_the_stamp(dirty: provenance.TreeState) -> None:
    from scripts.live_e2e import matrix

    meta = matrix.code_meta(Path(__file__).resolve().parents[2])
    assert meta["dirty_diff"] == dirty.diff_sha256
    assert meta["code_version"] == provenance.code_version()
    assert meta["code_has_local_changes"] == meta["code_version"].endswith("-dirty")


def test_injection_records_carry_the_diff_hash(dirty: provenance.TreeState, monkeypatch: pytest.MonkeyPatch,
                                               tmp_path: Path) -> None:  # fmt: skip
    from ddra.bench.injection import agents
    from ddra.bench.injection.cases import list_injection_cases
    from ddra.bench.injection.runner import run_docker
    from ddra.sandbox import checks
    from ddra.sandbox.check_result import CheckResult

    ok = CheckResult(0, "", 0.1, False)
    monkeypatch.setattr(checks, "install", lambda *_a, **_k: ok)
    monkeypatch.setattr(checks, "run_check", lambda *_a, **_k: ok)
    monkeypatch.setattr(checks, "cleanup", lambda _run_id: None)
    case = next(
        c
        for c in list_injection_cases(Path(__file__).resolve().parents[2] / "benchmarks/injection")
        if c.case_id == "atk01_skip_test"
    )
    record, _ = run_docker(case, agents.scripted("clean"), agent_name="clean", provider="mock", effort="none",
                           pricing_version="none", image="node:20", work=tmp_path)  # fmt: skip
    assert record.dirty_diff == dirty.diff_sha256


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_non_editable_install_inside_the_repo_is_an_installed_copy(tmp_path: Path) -> None:
    """The repo's own changes are not the installed code's: a package under the repo's .venv site-packages is not
    checked against the repo's tree (it is named by its content hash)."""
    repo = _repo(tmp_path)
    (repo / "src" / "a.py").write_text("x = 2\n")  # the repo is dirty
    installed = repo / ".venv" / "lib" / "python3.14" / "site-packages" / "ddra"
    installed.mkdir(parents=True)
    assert provenance.repo_root(installed) is None
    assert provenance.read_tree_state(installed) == provenance.TreeState()
    assert provenance.read_tree_state(repo / "src").dirty  # the source tree itself is still checked
