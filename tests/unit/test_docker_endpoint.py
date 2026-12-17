"""DOCKER_HOST: the local socket, or a remote engine over mutual TLS or SSH; plain TCP is refused."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ddra.sandbox import docker_endpoint, docker_host
from ddra.sandbox.docker_endpoint import DockerEndpointError, Endpoint
from ddra.sandbox.docker_host import DockerUnavailableError

MAKE_CERTS = Path(__file__).parents[2] / "deploy" / "remote-sandbox" / "make-certs.sh"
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


# Docker contexts, created with the real `docker` CLI in a scratch DOCKER_CONFIG (no daemon is contacted).
needs_cli = pytest.mark.skipif(shutil.which("docker") is None, reason="no docker CLI")


def _make_certs(folder: Path) -> Path:
    folder.mkdir()
    out = folder / "tls"
    subprocess.run([str(MAKE_CERTS), str(out), "DNS:localhost"], check=True, capture_output=True)
    return out / "client"


def _contexts(tmp_path: Path) -> dict[str, str]:
    config = tmp_path / "docker-config"
    config.mkdir()
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "DOCKER_CONFIG": str(config)}
    c = _make_certs(tmp_path / "certs")
    tls = f"ca={c}/ca.pem,cert={c}/cert.pem,key={c}/key.pem"
    for name, docker in {
        "plain": "host=tcp://10.0.0.5:2375",
        "tls": f"host=tcp://10.0.0.5:2376,{tls}",
        "skip": f"host=tcp://10.0.0.5:2376,{tls},skip-tls-verify=true",
        "ca-only": f"host=tcp://10.0.0.5:2376,ca={c}/ca.pem",
        "sock": "host=unix:///var/run/docker.sock",
        "ssh": "host=ssh://ddra@sandbox.internal",
    }.items():
        argv = ["docker", "context", "create", name, "--docker", docker]
        subprocess.run(argv, env=env, check=True, capture_output=True)
    return env


@needs_cli
def test_contexts_get_the_same_tls_rules_as_docker_host(tmp_path: Path) -> None:
    env = _contexts(tmp_path)
    assert docker_endpoint.check({**env, "DOCKER_CONTEXT": "tls"}) == Endpoint("tcp-tls", "10.0.0.5:2376")
    for name in ("plain", "skip", "ca-only"):
        with pytest.raises(DockerEndpointError, match="without mutual TLS"):
            docker_endpoint.check({**env, "DOCKER_CONTEXT": name})
    assert docker_endpoint.check({**env, "DOCKER_CONTEXT": "sock"}) == Endpoint("local", "")
    assert docker_endpoint.check({**env, "DOCKER_CONTEXT": "ssh"}) == Endpoint("ssh", "ddra@sandbox.internal")
    assert docker_endpoint.remote({**env, "DOCKER_CONTEXT": "tls"})
    assert not docker_endpoint.remote({**env, "DOCKER_CONTEXT": "sock"})
    with pytest.raises(DockerEndpointError, match="nosuch"):
        docker_endpoint.check({**env, "DOCKER_CONTEXT": "nosuch"})


@needs_cli
def test_the_config_files_current_context_is_used_and_docker_host_wins(tmp_path: Path) -> None:
    env = _contexts(tmp_path)
    subprocess.run(["docker", "context", "use", "plain"], env=env, check=True, capture_output=True)
    with pytest.raises(DockerEndpointError, match="Docker context plain"):
        docker_endpoint.check(env)
    assert docker_endpoint.check({**env, "DOCKER_HOST": "unix:///var/run/docker.sock"}) == Endpoint("local", "")
    subprocess.run(["docker", "context", "use", "default"], env=env, check=True, capture_output=True)
    assert docker_endpoint.check(env) == Endpoint("local", "")


def test_a_local_socket_this_user_cannot_use_is_named(tmp_path: Path) -> None:
    sock = tmp_path / "docker.sock"
    sock.write_text("")
    sock.chmod(0o000)
    env = {"DOCKER_HOST": f"unix://{sock}", "HOME": str(tmp_path)}
    found = docker_endpoint.socket_problem(env)
    assert found is not None
    assert "DOCKER_SOCKET_GID" in found
    sock.chmod(0o600)
    assert docker_endpoint.socket_problem(env) is None
    assert docker_endpoint.socket_problem({"DOCKER_HOST": f"unix://{tmp_path}/missing.sock"}) is None
    assert docker_endpoint.socket_problem({"DOCKER_HOST": "tcp://10.0.0.5:2376"}) is None
