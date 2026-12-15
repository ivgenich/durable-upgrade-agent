"""Build the Python run image that ecosystems.python.images describes, once per version, if it is not there yet."""

from ddra.ecosystems.python.images import dockerfile, tag
from ddra.sandbox.docker_runner import docker

BUILD_TIMEOUT_S = 900


class ImageBuildError(RuntimeError):
    pass


def ensure(minor: str) -> str:
    """The run image for `minor`, built if it is not there yet. Returns its tag."""
    name = tag(minor)
    if docker(["image", "inspect", "--format", "{{.Id}}", name]).exit_code == 0:
        return name
    built = docker(
        ["build", "-q", "--label", "ddra.image=python", "-t", name, "-"],
        stdin=dockerfile(minor).encode(),
        timeout_s=BUILD_TIMEOUT_S,
    )
    if built.exit_code != 0 or built.timed_out:
        raise ImageBuildError(f"docker build {name} failed (rc {built.exit_code}): {built.output[-800:]}")
    return name
