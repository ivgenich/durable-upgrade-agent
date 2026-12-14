import subprocess

import pytest

from ddra.core.images import NODE_IMAGE
from ddra.sandbox.docker_runner import HELPER_IMAGE
from tests.helpers import require_docker


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "docker: needs a running Docker daemon (skipped without one; fails when DDRA_REQUIRE_DOCKER=1)"
    )


def pytest_runtest_setup(item: pytest.Item) -> None:
    if item.get_closest_marker("docker"):
        require_docker()


@pytest.fixture(scope="session")
def node_image() -> str:
    for image in (NODE_IMAGE, HELPER_IMAGE):
        proc = subprocess.run(["docker", "pull", "-q", image], capture_output=True, timeout=900, check=False)
        if proc.returncode != 0:
            pytest.fail(f"docker pull {image} failed: {proc.stderr.decode(errors='replace')[-500:]}")
    return NODE_IMAGE
