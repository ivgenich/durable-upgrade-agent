"""What a failed `docker info` means at start: a wrong setting stops ddra-serve, an outage does not."""

import pytest

from ddra.sandbox import runtime_check
from ddra.sandbox.runtime_check import SandboxEngineTLSError, SandboxEngineUnreachableError, SandboxRuntimeError


def _check(code: int, err: str) -> None:
    runtime_check.check("runsc", "runsc", run=lambda _argv: (code, err))


def test_no_docker_cli_is_a_setting_error() -> None:
    with pytest.raises(SandboxRuntimeError, match="docker CLI") as info:
        _check(runtime_check.NO_CLI, "docker: command not found")
    assert not isinstance(info.value, SandboxEngineUnreachableError)
    assert info.value.health == "docker CLI missing"


def test_permission_denied_on_the_socket_names_the_group_setting() -> None:
    err = "permission denied while trying to connect to the Docker daemon socket at unix:///var/run/docker.sock"
    with pytest.raises(SandboxRuntimeError, match="DOCKER_SOCKET_GID") as info:
        _check(1, err)
    assert not isinstance(info.value, SandboxEngineUnreachableError)


def test_a_tls_failure_is_an_outage_named_tls() -> None:
    with pytest.raises(SandboxEngineTLSError, match="TLS handshake"):
        _check(1, "tls: failed to verify certificate: x509: certificate has expired or is not yet valid")


def test_no_answer_is_an_outage() -> None:
    with pytest.raises(SandboxEngineUnreachableError, match="is the Docker daemon running") as info:
        _check(1, "Cannot connect to the Docker daemon at tcp://10.0.0.5:2376. Is the docker daemon running?")
    assert not isinstance(info.value, SandboxEngineTLSError)
    with pytest.raises(SandboxEngineUnreachableError):
        _check(-1, "no answer")


@pytest.mark.parametrize(
    "err",
    [
        "Failed to initialize: unable to resolve docker endpoint: open /run/docker-tls/key.pem: permission denied",
        "Failed to initialize: unable to resolve docker endpoint: open /run/t/ca.pem: no such file or directory",
        "failed to load TLS config: ca.pem seems invalid",
        'could not read CA certificate "/run/t/ca.pem": open /run/t/ca.pem: no such file or directory',
    ],
)
def test_unreadable_or_missing_tls_files_are_a_setting_error(err: str) -> None:
    with pytest.raises(SandboxRuntimeError, match="DOCKER_CERT_PATH") as info:
        _check(1, err)
    assert not isinstance(info.value, SandboxEngineUnreachableError)
    assert "DOCKER_SOCKET_GID" not in str(info.value)
    assert info.value.health == "TLS files not readable"


class _Done:
    def __init__(self, stdout: bytes, stderr: bytes) -> None:
        self.returncode, self.stdout, self.stderr = 0, stdout, stderr


@pytest.mark.parametrize("stdout", [b"null\n", b""])
def test_exit_0_with_no_server_section_is_an_outage(monkeypatch: pytest.MonkeyPatch, stdout: bytes) -> None:
    """Newer docker CLIs exit 0 and print `null` when the engine does not answer (seen on the CI runner)."""
    err = b"Cannot connect to the Docker daemon at unix:///nonexistent/docker.sock. Is the docker daemon running?"
    monkeypatch.setattr("ddra.sandbox.runtime_check.subprocess.run", lambda *_a, **_k: _Done(stdout, err))
    assert runtime_check.run_output(runtime_check.INFO) == (runtime_check.NO_SERVER, err.decode())
    with pytest.raises(SandboxEngineUnreachableError, match="no server answer"):
        runtime_check.check("runsc", "runsc")


def test_exit_0_with_no_server_section_and_a_tls_error_is_named_tls(monkeypatch: pytest.MonkeyPatch) -> None:
    err = b"tls: failed to verify certificate: x509: certificate has expired or is not yet valid"
    monkeypatch.setattr("ddra.sandbox.runtime_check.subprocess.run", lambda *_a, **_k: _Done(b"null\n", err))
    with pytest.raises(SandboxEngineTLSError, match=r"TLS handshake \(no server answer\)") as info:
        runtime_check.check("runsc", "runsc")
    assert "exit" not in str(info.value)  # not "docker info exit -1000"


def test_a_tls_failure_with_a_real_exit_names_the_exit() -> None:
    with pytest.raises(SandboxEngineTLSError, match=r"docker info exit 1\)"):
        _check(1, "tls: failed to verify certificate: x509: certificate has expired or is not yet valid")


def test_no_server_cannot_be_a_real_exit_or_signal() -> None:
    """A process killed by signal N returns -N (SIGINT: -2); an exit status is 0 to 255."""
    assert runtime_check.NO_SERVER < -255
