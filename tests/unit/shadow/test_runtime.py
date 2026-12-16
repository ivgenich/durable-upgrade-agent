"""Shadow repair and grade use the runtime the environment names, and refuse to run without a required one."""

import json

import pytest

from ddra.sandbox import docker_host
from ddra.sandbox.runtime_check import Output, SandboxRuntimeError
from ddra.shadow import runtime


def docker_with(*names: str) -> Output:
    return lambda _argv: (0, json.dumps({n: {} for n in names}))


@pytest.fixture(autouse=True)
def _reset() -> object:
    yield
    docker_host.configure(runtime="runc")


def test_default_is_runc_with_no_docker_call() -> None:
    def no_call(_argv: list[str]) -> tuple[int, str]:
        raise AssertionError("docker info was called")

    assert runtime.configure({}, no_call) == "runc"
    assert docker_host.runtime() == "runc"


def test_required_runsc_is_used_when_docker_has_it() -> None:
    env = {"DDRA_SANDBOX_RUNTIME": "runsc", "DDRA_REQUIRE_SANDBOX_RUNTIME": "runsc"}
    assert runtime.configure(env, docker_with("runc", "runsc")) == "runsc"
    assert docker_host.runtime() == "runsc"


@pytest.mark.parametrize(
    ("env", "docker", "message"),
    [
        ({"DDRA_SANDBOX_RUNTIME": "runsc", "DDRA_REQUIRE_SANDBOX_RUNTIME": "runsc"}, ("runc",), "no runtime named"),
        ({"DDRA_REQUIRE_SANDBOX_RUNTIME": "runsc"}, ("runc", "runsc"), "set DDRA_SANDBOX_RUNTIME=runsc"),
        ({"DDRA_SANDBOX_RUNTIME": "kata"}, ("runc",), "use runc or runsc"),
    ],
)
def test_refused(env: dict[str, str], docker: tuple[str, ...], message: str) -> None:
    with pytest.raises(SandboxRuntimeError, match=message):
        runtime.configure(env, docker_with(*docker))
    assert docker_host.runtime() == "runc"
