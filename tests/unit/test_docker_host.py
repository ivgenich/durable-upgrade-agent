"""Docker on demand: `docker info`, then `open -a Docker` on macOS and a bounded wait; the check container runtime."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from ddra.sandbox import checks, docker_host, volumes
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_host import DockerUnavailableError
from ddra.sandbox.docker_runner import Completed, RunSpec, SandboxInfraError, run_argv
from ddra.workflows import durable_retry

REAL_ENSURE = docker_host.__dict__["ensure_docker"]  # replaced only for the other unit tests (conftest)


@dataclass
class Host:
    """A fake `docker` CLI: `docker info` fails until Docker has been opened and `up_after` more checks passed."""

    up_after: int | None = 0  # None: never comes up
    opened: bool = False
    calls: list[list[str]] = field(default_factory=list)
    now: float = 0.0
    infos_after_open: int = 0

    def run(self, argv: list[str]) -> int:
        self.calls.append(argv)
        if argv == ["open", "-a", "Docker"]:
            self.opened = True
            return 0
        assert argv == ["docker", "info"]
        if not self.opened:
            return 1
        self.infos_after_open += 1
        return 0 if self.up_after is not None and self.infos_after_open > self.up_after else 1

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def clock(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("DOCKER_HOST", raising=False)  # a remote-engine test run must not change these
    docker_host.forget()
    docker_host.configure()
    yield
    docker_host.forget()
    docker_host.configure()


def _ensure(host: Host, platform: str = "darwin", **kw: float) -> None:
    REAL_ENSURE(run=host.run, sleep=host.sleep, clock=host.clock, platform=platform, **kw)


def test_running_docker_is_not_started_again() -> None:
    host = Host(opened=True)
    _ensure(host)
    assert host.calls == [["docker", "info"]]


def test_docker_desktop_is_opened_and_waited_for_on_macos() -> None:
    host = Host(up_after=2)
    _ensure(host)
    assert host.calls == [["docker", "info"], ["open", "-a", "Docker"], *[["docker", "info"]] * 3]
    assert host.now == pytest.approx(3 * docker_host.POLL_S)


def test_docker_that_never_starts_raises_the_sandbox_infra_error_after_the_wait() -> None:
    host = Host(up_after=None)
    docker_host.configure(start_s=30)
    with pytest.raises(DockerUnavailableError, match="within 30s") as info:
        _ensure(host)
    assert isinstance(info.value, SandboxInfraError)
    assert 30 <= host.now <= 30 + docker_host.POLL_S  # the wait is bounded by DDRA_DOCKER_START_S
    assert host.calls.count(["open", "-a", "Docker"]) == 1


def test_off_macos_nothing_is_started() -> None:
    host = Host(up_after=0)
    with pytest.raises(DockerUnavailableError):
        _ensure(host, platform="linux")
    assert ["open", "-a", "Docker"] not in host.calls


def test_a_recent_success_is_reused() -> None:
    host = Host(opened=True)
    _ensure(host)
    _ensure(host)
    assert host.calls == [["docker", "info"]]
    host.now += docker_host.OK_TTL_S + 1
    _ensure(host)
    assert len(host.calls) == 2


def _tree(tmp_path: Path) -> CanonicalTree:
    (tmp_path / "package.json").write_text("{}")
    return CanonicalTree.from_dir(tmp_path)


def test_install_checks_docker_before_any_docker_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    touched: list[str] = []

    def down(**_: object) -> None:
        raise DockerUnavailableError("down")

    monkeypatch.setattr(docker_host, "ensure_docker", down)
    monkeypatch.setattr(volumes, "fill", lambda *a, **k: touched.append("fill"))
    monkeypatch.setattr(checks, "run", lambda spec: touched.append("run"))
    with pytest.raises(DockerUnavailableError):
        checks.install(_tree(tmp_path), run_id="r", image="img", snapshot_dir=tmp_path / "snap")
    tree = _tree(tmp_path)
    tree.deps_snapshot = tmp_path
    with pytest.raises(DockerUnavailableError):
        checks.run_check(tree, run_id="r", check_no=1, image="img", command="npm test")
    assert touched == []


def test_runsc_adds_the_runtime_flag_and_runc_adds_none() -> None:
    spec = RunSpec(name="ddra-x", image="img", mounts=(), script="true", timeout_s=5)
    assert not any(a.startswith("--runtime") for a in run_argv(spec))
    gvisor = run_argv(RunSpec(name="ddra-x", image="img", mounts=(), script="true", timeout_s=5, runtime="runsc"))
    assert gvisor[:4] == ["docker", "run", "--rm", "--runtime=runsc"]
    with pytest.raises(ValueError, match="runtime"):
        run_argv(RunSpec(name="ddra-x", image="img", mounts=(), script="true", timeout_s=5, runtime="kata"))


def test_checks_use_the_configured_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[RunSpec] = []

    def fake_run(spec: RunSpec) -> Completed:
        seen.append(spec)
        return Completed(0, "ok", 0.1, False)

    monkeypatch.setattr(checks, "run", fake_run)
    docker_host.configure(runtime="runsc")
    tree = _tree(tmp_path)
    tree.deps_snapshot = tmp_path
    checks.run_check(tree, run_id="r", check_no=1, image="img", command="npm test", work_bytes=256 * 1024**2)
    assert [s.runtime for s in seen] == ["runsc"]


def test_the_durable_retry_waits_docker_out_and_only_docker() -> None:
    slept: list[float] = []
    answers: list[object] = [DockerUnavailableError("down"), DockerUnavailableError("down"), "ok"]

    def step() -> object:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert durable_retry.sandbox(step, sleep=slept.append) == "ok"
    assert len(slept) == 2

    def too_small() -> object:
        raise SandboxInfraError("check work area could not be prepared")

    with pytest.raises(SandboxInfraError, match="work area"):
        durable_retry.sandbox(too_small, sleep=slept.append)
    assert len(slept) == 2  # not retried

    def never() -> object:
        raise DockerUnavailableError("down")

    with pytest.raises(durable_retry.SandboxUnavailableError) as info:
        durable_retry.sandbox(never, sleep=lambda _s: None)
    assert info.value.reason == "docker_unavailable"


def _rc125(spec: RunSpec) -> Completed:
    raise SandboxInfraError("docker run failed (rc 125): Cannot connect to the Docker daemon")


@pytest.mark.parametrize("info_rc", [1, 0])
def test_a_docker_failure_inside_the_ok_window_is_rechecked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, info_rc: int
) -> None:
    """Docker quit 10 s after a passing `docker info`: the `docker run` exit 125 becomes DockerUnavailableError
    (waited out) when the daemon is gone, and stays a plain SandboxInfraError when it is up."""
    infos: list[list[str]] = []

    def info(argv: list[str]) -> int:
        infos.append(argv)
        return info_rc

    monkeypatch.setattr(checks, "run", _rc125)
    monkeypatch.setattr(docker_host, "run_command", info)
    tree = _tree(tmp_path)
    tree.deps_snapshot = tmp_path
    expected = DockerUnavailableError if info_rc else SandboxInfraError
    with pytest.raises(SandboxInfraError) as caught:
        checks.run_check(tree, run_id="r", check_no=1, image="img", command="npm test", work_bytes=256 * 1024**2)
    assert type(caught.value) is expected
    assert infos == [["docker", "info"]]


def test_sandbox_call_forgets_the_cached_success() -> None:
    host = Host(up_after=0, opened=True)
    REAL_ENSURE(run=host.run, sleep=host.sleep, clock=host.clock)
    with pytest.raises(DockerUnavailableError), docker_host.sandbox_call(run=lambda argv: 1):
        raise SandboxInfraError("rc 125")
    calls = len(host.calls)
    REAL_ENSURE(run=host.run, sleep=host.sleep, clock=host.clock)  # within OK_TTL_S, but asked again
    assert len(host.calls) == calls + 1
