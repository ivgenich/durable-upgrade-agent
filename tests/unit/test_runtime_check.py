"""DDRA_REQUIRE_SANDBOX_RUNTIME: ddra-serve refuses to start unless repo code will run under the required runtime."""

import json
import os
from pathlib import Path

import pytest

from ddra.app.main import create_app
from ddra.core.config import Settings
from ddra.sandbox.runtime_check import INFO, SandboxRuntimeError, check

NO_FILES = (Path(__file__).parent / "does-not-exist.env",)
WITH_RUNSC = json.dumps({"io.containerd.runc.v2": {}, "runc": {}, "runsc": {"path": "/usr/bin/runsc"}})
RUNC_ONLY = json.dumps({"io.containerd.runc.v2": {}, "runc": {}})


class Docker:
    def __init__(self, code: int, out: str) -> None:
        self.code, self.out = code, out
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(argv)
        return self.code, self.out


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("DDRA_") or name == "ANTHROPIC_API_KEY":
            monkeypatch.delenv(name)


def test_nothing_required_asks_docker_nothing() -> None:
    docker = Docker(1, "")
    check("runc", None, docker)
    assert docker.calls == []


def test_the_required_runtime_registered_in_docker_passes() -> None:
    docker = Docker(0, WITH_RUNSC + "\n")
    check("runsc", "runsc", docker)
    assert docker.calls == [INFO]


def test_a_different_configured_runtime_is_refused_before_docker_is_asked() -> None:
    docker = Docker(0, WITH_RUNSC)
    with pytest.raises(SandboxRuntimeError, match="DDRA_SANDBOX_RUNTIME is runc"):
        check("runc", "runsc", docker)
    assert docker.calls == []


def test_docker_without_the_runtime_is_refused_and_named() -> None:
    with pytest.raises(SandboxRuntimeError, match=r"no runtime named runsc \(it has: io.containerd.runc.v2, runc\)"):
        check("runsc", "runsc", Docker(0, RUNC_ONLY))


@pytest.mark.parametrize(("code", "out"), [(1, ""), (-1, ""), (0, "not json"), (0, "[]")])
def test_a_docker_that_cannot_answer_is_refused(code: int, out: str) -> None:
    with pytest.raises(SandboxRuntimeError):
        check("runsc", "runsc", Docker(code, out))


def test_the_setting_reads_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DDRA_REQUIRE_SANDBOX_RUNTIME", "runsc")
    s = Settings(_env_file=NO_FILES)  # type: ignore[call-arg]
    assert s.require_sandbox_runtime == "runsc"
    assert Settings(_env_file=NO_FILES, require_sandbox_runtime=None).require_sandbox_runtime is None  # type: ignore[call-arg]


def test_the_service_refuses_to_start_on_a_runtime_mismatch() -> None:
    s = Settings(_env_file=NO_FILES, sandbox_runtime="runc", require_sandbox_runtime="runsc")  # type: ignore[call-arg]
    with pytest.raises(SandboxRuntimeError, match="set DDRA_SANDBOX_RUNTIME=runsc"):
        create_app(s)
