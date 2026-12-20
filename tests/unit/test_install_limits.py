"""Installs hold an install slot for their whole egress session, and a used-up Docker address pool is waited out
(docs/RESULTS-burst-1.md: two runs ended FAILED with EgressError when 4 slots let installs make networks freely)."""

import threading
import time
from collections.abc import Iterator

import pytest

from ddra.core.config import ACTIVE_RUNS_PER_CHECK, Settings
from ddra.sandbox import check_limits, egress_proxy
from ddra.sandbox.docker_runner import Completed
from ddra.sandbox.egress_proxy import EgressError, NetworkPoolExhaustedError
from ddra.workflows import durable_retry
from ddra.workflows.durable_retry import SandboxUnavailableError

RUN = "ddra:v1:acme/widget:7:" + "a" * 40
POOL_TEXT = "Error response from daemon: all predefined address pools have been fully subnetted"


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    yield
    check_limits.configure()


class FakeDocker:
    """`docker` for egress_proxy: every call is logged; `network create` answers `network_answer`."""

    def __init__(self, network_answer: Completed | None = None) -> None:
        self.calls: list[list[str]] = []
        self.network_answer = network_answer or Completed(0, "net-id", 0.0, False)
        self.lock = threading.Lock()

    def __call__(self, args: list[str], **_kw: object) -> Completed:
        with self.lock:
            self.calls.append(args)
        if args[:2] == ["network", "create"]:
            return self.network_answer
        return Completed(0, "", 0.0, False)

    def made(self) -> int:
        return sum(1 for c in self.calls if c[:2] == ["network", "create"])


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeDocker:
    docker = FakeDocker()
    monkeypatch.setattr(egress_proxy, "docker", docker)
    monkeypatch.setattr(egress_proxy, "_proxy_ip", lambda _names: "10.0.0.2")
    monkeypatch.setattr(egress_proxy, "_wait_ready", lambda _proxy: None)
    return docker


def test_settings_defaults_bound_installs_and_active_runs_per_check_slot() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.max_concurrent_installs == check_limits.DEFAULT_MAX_INSTALLS == 4
    assert settings.active_runs_limit == ACTIVE_RUNS_PER_CHECK == 5
    two = Settings(_env_file=None, max_concurrent_checks=2)  # type: ignore[call-arg]
    assert two.active_runs_limit == 10
    set_ = Settings(_env_file=None, max_concurrent_checks=2, max_active_runs=3)  # type: ignore[call-arg]
    assert set_.active_runs_limit == 3


def test_a_second_install_waits_for_the_first_ones_slot(fake: FakeDocker) -> None:
    check_limits.configure(max_installs=1)
    inside = threading.Event()
    release = threading.Event()

    def holder() -> None:
        with egress_proxy.session(RUN, lifetime_s=60):
            inside.set()
            release.wait(5)

    def other() -> None:
        with egress_proxy.session(RUN + "b", lifetime_s=60):
            pass

    a = threading.Thread(target=holder)
    a.start()
    assert inside.wait(5)
    b = threading.Thread(target=other)
    b.start()
    time.sleep(0.2)
    assert fake.made() == 1  # the other made no network while the holder had the only slot
    assert check_limits.installs_in_use() == 1
    release.set()
    a.join(5)
    b.join(5)
    assert fake.made() == 2
    assert check_limits.installs_in_use() == 0


def test_a_used_up_address_pool_raises_its_own_error_and_cleans_up(fake: FakeDocker) -> None:
    fake.network_answer = Completed(1, POOL_TEXT, 0.0, False)
    names = egress_proxy.EgressNames.for_run(RUN)
    with pytest.raises(NetworkPoolExhaustedError, match="fully subnetted"), egress_proxy.session(RUN, lifetime_s=60):
        pytest.fail("the session must not start")
    assert fake.calls[-2:] == [["rm", "-f", names.proxy], ["network", "rm", "-f", names.network]]
    assert not any(c[:2] == ["run", "-d"] for c in fake.calls)  # no proxy was started for the failed attempt
    assert check_limits.installs_in_use() == 0


def test_the_older_docker_text_for_a_used_up_pool_counts_too(fake: FakeDocker) -> None:
    text = "could not find an available, non-overlapping IPv4 address pool among the defaults to assign to the network"
    fake.network_answer = Completed(1, text, 0.0, False)
    with pytest.raises(NetworkPoolExhaustedError), egress_proxy.session(RUN, lifetime_s=60):
        pass


def test_another_network_failure_stays_a_plain_egress_error(fake: FakeDocker) -> None:
    fake.network_answer = Completed(1, "plugin macvlan not found", 0.0, False)
    with pytest.raises(EgressError) as raised, egress_proxy.session(RUN, lifetime_s=60):
        pass
    assert not isinstance(raised.value, NetworkPoolExhaustedError)


def test_the_workflow_waits_out_a_used_up_pool() -> None:
    answers: list[Exception | str] = [NetworkPoolExhaustedError("pool"), NetworkPoolExhaustedError("pool"), "ok"]
    slept: list[float] = []

    def call() -> str:
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    assert durable_retry.sandbox(call, sleep=slept.append) == "ok"
    assert slept == list(durable_retry.OUTAGE_DELAYS_S[:2])


def test_a_pool_that_stays_used_up_ends_as_an_outage_after_the_schedule() -> None:
    slept: list[float] = []

    def call() -> str:
        raise NetworkPoolExhaustedError("pool")

    with pytest.raises(SandboxUnavailableError, match="NetworkPoolExhaustedError"):
        durable_retry.sandbox(call, sleep=slept.append)
    assert slept == list(durable_retry.OUTAGE_DELAYS_S)


def test_any_other_egress_error_is_not_retried() -> None:
    slept: list[float] = []

    def call() -> str:
        raise EgressError("proxy did not start")

    with pytest.raises(EgressError):
        durable_retry.sandbox(call, sleep=slept.append)
    assert slept == []
