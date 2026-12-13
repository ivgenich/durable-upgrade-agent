from datetime import UTC, datetime, timedelta

from ddra.sandbox.docker_runner import resource_name
from ddra.sandbox.resources import parse_time
from ddra.sandbox.sweep import sweep
from tests.fakes.docker_sweep import FakeDocker, FakeRuns

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
YOUNG = "2026-12-13T11:55:00.123456789Z"  # 5 minutes old
OLD = "2026-12-12T09:00:00+02:00"  # over a day old
ACTIVE = "ddra:v1:acme/widget:7:" + "a" * 40
DONE = "ddra:v1:acme/widget:6:" + "b" * 40


def _run(docker: FakeDocker, runs: FakeRuns) -> list[str]:
    sweep(runs.as_conn(), grace=timedelta(hours=1), docker_fn=docker, now=NOW)
    return docker.removed


def test_terminal_run_is_swept_even_when_young() -> None:
    docker, deps = FakeDocker(), resource_name(DONE, "deps")
    docker.add_volume(deps, YOUNG, run_key=DONE)
    docker.add_container("c1", resource_name(DONE, "check-1-run"), YOUNG, run_key=DONE)
    assert _run(docker, FakeRuns({DONE: True})) == [resource_name(DONE, "check-1-run"), deps]


def test_active_run_is_spared_even_when_old() -> None:
    docker = FakeDocker()
    docker.add_volume(resource_name(ACTIVE, "deps"), OLD, run_key=ACTIVE)
    docker.add_volume(resource_name(f"{ACTIVE}:base", "deps"), OLD, run_key=f"{ACTIVE}:base")  # verify key
    docker.add_container("c1", resource_name(ACTIVE, "install"), OLD, run_key=ACTIVE)
    result = sweep(FakeRuns({ACTIVE: False}).as_conn(), grace=timedelta(hours=1), docker_fn=docker, now=NOW)
    assert docker.removed == []
    assert len(result.spared) == 3


def test_unknown_but_young_is_spared() -> None:
    docker = FakeDocker()
    docker.add_volume(resource_name("bench-case-1-abc123", "deps"), YOUNG, run_key="bench-case-1-abc123")
    docker.add_container("c1", "eager_turing", YOUNG)  # an unnamed helper with no run label
    assert _run(docker, FakeRuns()) == []


def test_unknown_and_old_is_swept() -> None:
    docker, bench = FakeDocker(), resource_name("bench-case-1-abc123", "deps")
    docker.add_volume(bench, OLD, run_key="bench-case-1-abc123")
    docker.add_volume("ddra-gone-run-deps-0123456789", OLD)  # unlabelled, matches no active run
    assert sorted(_run(docker, FakeRuns({DONE: True}))) == sorted([bench, "ddra-gone-run-deps-0123456789"])


def test_unlabelled_resource_of_active_run_is_spared_by_name() -> None:
    docker = FakeDocker()
    docker.add_volume(resource_name(ACTIVE, "deps"), OLD)
    docker.add_volume(resource_name(f"{ACTIVE}:patched", "check-1"), OLD)
    assert _run(docker, FakeRuns({ACTIVE: False})) == []


def test_unreadable_creation_time_is_spared() -> None:
    docker = FakeDocker()
    docker.add_volume("ddra-x-deps-0123456789", "", run_key="bench-x")
    assert _run(docker, FakeRuns()) == []


def test_parse_time_handles_nanoseconds_and_offsets() -> None:
    assert parse_time(YOUNG) == datetime(2026, 12, 13, 11, 55, 0, 123456, tzinfo=UTC)
    assert parse_time(OLD) == datetime(2026, 12, 12, 7, 0, tzinfo=UTC)
    assert parse_time("not a time") is None
