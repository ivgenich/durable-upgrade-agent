import pytest

from ddra.sandbox import docker_host


@pytest.fixture(autouse=True)
def _docker_is_up(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests fake the docker calls themselves: the on-demand start (sandbox/docker_host.py) must never run
    `docker info` or `open -a Docker` on the machine running the tests. test_docker_host.py tests the real one."""
    monkeypatch.setattr(docker_host, "ensure_docker", lambda **_: None)
