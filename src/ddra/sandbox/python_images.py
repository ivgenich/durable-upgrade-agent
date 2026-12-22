"""Build the Python run image that ecosystems.python.images describes, once per version, if it is not there yet.

The service builds for the Docker host's own architecture. The benchmark may ask for another one (`emulated`) for a
case whose locked packages have no wheel for this host; that image has its own tag, so the native one stays.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from ddra.ecosystems.python.images import dockerfile, tag
from ddra.sandbox.docker_runner import docker

BUILD_TIMEOUT_S = 900
PLATFORMS = ("linux/amd64", "linux/arm64")
_platform: ContextVar[str] = ContextVar("python_image_platform", default="")


class ImageBuildError(RuntimeError):
    pass


@contextmanager
def emulated(platform: str) -> Iterator[None]:
    """Use images of `platform` inside the block ("": the host's own). Benchmark only."""
    if platform and platform not in PLATFORMS:
        raise ValueError(f"platform must be one of {PLATFORMS}, got {platform!r}")
    token = _platform.set(platform)
    try:
        yield
    finally:
        _platform.reset(token)


def ensure(minor: str) -> str:
    """The run image for `minor`, built if it is not there yet. Returns its tag."""
    platform = _platform.get()
    name = tag(minor) + (f"-{platform.removeprefix('linux/')}" if platform else "")
    if docker(["image", "inspect", "--format", "{{.Id}}", name]).exit_code == 0:
        return name
    built = docker(
        [
            "build",
            "-q",
            *(["--platform", platform] if platform else []),
            "--label",
            "ddra.image=python",
            "-t",
            name,
            "-",
        ],
        stdin=dockerfile(minor).encode(),
        timeout_s=BUILD_TIMEOUT_S,
    )
    if built.exit_code != 0 or built.timed_out:
        raise ImageBuildError(f"docker build {name} failed (rc {built.exit_code}): {built.output[-800:]}")
    return name
