"""DOCKER_HOST: the local socket, or a remote engine over mutual TLS or SSH; plain TCP is refused."""

from pathlib import Path

import pytest

from ddra.sandbox import docker_endpoint, docker_host
from ddra.sandbox.docker_endpoint import DockerEndpointError, Endpoint
from ddra.sandbox.docker_host import DockerUnavailableError

REAL_ENSURE = docker_host.__dict__["ensure_docker"]  # replaced only for the other unit tests (conftest)


def _certs(tmp_path: Path, names: tuple[str, ...] = docker_endpoint.CERT_FILES) -> str:
    for name in names:
        (tmp_path / name).write_text("stand-in")
    return str(tmp_path)


@pytest.mark.parametrize("value", ["", "unix:///var/run/docker.sock", "npipe:////./pipe/docker_engine"])
def test_unset_or_a_socket_is_the_local_engine(value: str) -> None:
    assert docker_endpoint.check({"DOCKER_HOST": value}) == Endpoint("local", "")
    assert not docker_endpoint.remote({"DOCKER_HOST": value})


def test_tcp_with_mutual_tls_is_accepted(tmp_path: Path) -> None:
    env = {"DOCKER_HOST": "tcp://sandbox.internal:2376", "DOCKER_TLS_VERIFY": "1", "DOCKER_CERT_PATH": _certs(tmp_path)}
    endpoint = docker_endpoint.check(env)
    assert endpoint == Endpoint("tcp-tls", "sandbox.internal:2376")
    assert endpoint.describe() == "remote Docker engine (tcp-tls, sandbox.internal:2376)"
    assert docker_endpoint.remote(env)


@pytest.mark.parametrize("verify", [None, "", "0", "true"])
def test_tcp_without_tls_verification_is_refused(tmp_path: Path, verify: str | None) -> None:
    env = {"DOCKER_HOST": "tcp://10.0.0.5:2375", "DOCKER_CERT_PATH": _certs(tmp_path)}
    if verify is not None:
        env["DOCKER_TLS_VERIFY"] = verify
    with pytest.raises(DockerEndpointError, match="without DOCKER_TLS_VERIFY=1"):
        docker_endpoint.check(env)


def test_tcp_tls_needs_every_client_file(tmp_path: Path) -> None:
    env = {"DOCKER_HOST": "tcp://h:2376", "DOCKER_TLS_VERIFY": "1"}
    with pytest.raises(DockerEndpointError, match="needs DOCKER_CERT_PATH"):
        docker_endpoint.check(env)
    env["DOCKER_CERT_PATH"] = _certs(tmp_path, ("ca.pem", "cert.pem"))
    with pytest.raises(DockerEndpointError, match=r"lacks key\.pem"):
        docker_endpoint.check(env)


def test_ssh_is_a_remote_engine() -> None:
    env = {"DOCKER_HOST": "ssh://ddra@sandbox.internal"}
    assert docker_endpoint.check(env) == Endpoint("ssh", "ddra@sandbox.internal")
    assert docker_endpoint.remote(env)


def test_an_unknown_scheme_is_refused() -> None:
    with pytest.raises(DockerEndpointError, match="must start with"):
        docker_endpoint.check({"DOCKER_HOST": "http://h:2375"})


def test_a_remote_engine_that_does_not_answer_is_not_started_with_docker_desktop() -> None:
    calls: list[list[str]] = []

    def run(argv: list[str]) -> int:
        calls.append(argv)
        return 1

    docker_host.forget()
    with pytest.raises(DockerUnavailableError, match="remote Docker engine"):
        REAL_ENSURE(run=run, sleep=lambda _s: None, clock=lambda: 0.0, platform="darwin", remote=True)
    assert calls == [["docker", "info"]]
    docker_host.forget()
