"""A repair round waits out a Docker daemon that is still starting (a Mac with Docker Desktop quit), on DBOS."""

from pathlib import Path
from typing import Any

import pytest
from dbos import DBOS

from ddra.agent.mock_provider import MockProvider
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.sandbox.docker_host import DockerUnavailableError
from ddra.workflows import durable_retry
from ddra.workflows.round_rebuild import ensure_snapshot
from tests.integration.test_repair_round import SCRIPT, Env, _run, env  # noqa: F401 - env is a fixture

pytestmark = pytest.mark.integration


def _names(workflow_id: str) -> list[str]:
    return [st["function_name"] for st in DBOS.list_workflow_steps(workflow_id)]


def test_install_and_check_wait_for_docker_durably(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(durable_retry, "OUTAGE_DELAYS_S", (0.01, 0.01, 0.01))
    down = {"install": 1, "check": 2}
    install, run_check = env.sandbox.install, env.sandbox.run_check

    def flaky_install(tree: CanonicalTree, **kw: Any) -> CheckResult:
        if down["install"]:
            down["install"] -= 1
            raise DockerUnavailableError("Docker Desktop did not answer")
        return install(tree, **kw)

    def flaky_check(tree: CanonicalTree, **kw: Any) -> CheckResult:
        if down["check"]:
            down["check"] -= 1
            raise DockerUnavailableError("Docker Desktop did not answer")
        return run_check(tree, **kw)

    monkeypatch.setattr(checks, "install", flaky_install)
    monkeypatch.setattr(checks, "run_check", flaky_check)
    env.configure(MockProvider(list(SCRIPT)))
    assert _run(env.spec(), "round-docker")["outcome"] == "done"
    names = _names("round-docker")
    assert names.count("DBOS.sleep") == 3
    assert len([n for n in names if n.endswith("install_step")]) == 2
    assert env.sandbox.installs == [Path(env.spec()["snapshot_dir"])]


def test_docker_that_stays_down_ends_the_round_docker_unavailable(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(durable_retry, "OUTAGE_DELAYS_S", (0.01,))

    def down(tree: CanonicalTree, **kw: Any) -> CheckResult:
        raise DockerUnavailableError("down")

    monkeypatch.setattr(checks, "install", down)
    env.configure(MockProvider(list(SCRIPT)))
    with pytest.raises(durable_retry.SandboxUnavailableError) as info:
        _run(env.spec(), "round-docker-down")
    assert info.value.reason == "docker_unavailable"


def test_the_wiped_snapshot_re_install_waits_for_docker_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """After a reboot /tmp is wiped and Docker Desktop is often still starting: the re-install waits for it."""
    monkeypatch.setattr(durable_retry, "OUTAGE_DELAYS_S", (5.0, 5.0))
    tree = CanonicalTree.from_dir(_tiny_repo(tmp_path))
    snapshot = tmp_path / "snap"
    down = {"n": 2}
    slept: list[float] = []

    def install(t: CanonicalTree, *, snapshot_dir: Path, **kw: Any) -> CheckResult:
        if down["n"]:
            down["n"] -= 1
            raise DockerUnavailableError("starting")
        snapshot_dir.mkdir()
        t.deps_snapshot = snapshot_dir
        return CheckResult(exit_code=0, output_tail="", duration_s=0.1, timed_out=False)

    monkeypatch.setattr(checks, "install", install)
    ensure_snapshot(tree, run_id="r", image="img", snapshot=str(snapshot), sleep=slept.append)
    assert slept == [5.0, 5.0]  # plain waits, not DBOS.sleep: none is recorded
    assert snapshot.is_dir()
    down["n"] = 5
    snapshot.rmdir()
    with pytest.raises(durable_retry.SandboxUnavailableError):
        ensure_snapshot(tree, run_id="r", image="img", snapshot=str(snapshot), sleep=slept.append)


def _tiny_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text('{"name": "x"}')
    return repo
