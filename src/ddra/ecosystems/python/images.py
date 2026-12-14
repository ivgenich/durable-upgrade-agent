"""The images Python projects install and test in: a pinned `python:3.x-slim-bookworm` plus a pinned uv binary.

Both inputs are pinned by digest (the multi-arch index), like core.images: the Python base per supported version,
and uv's own distroless image, which holds nothing but the `uv` binary at /uv. The run image is built locally from
the two, once per version (`docker build` with the Dockerfile on stdin, no build context), and tagged with a hash of
that Dockerfile, so a changed pin builds a new tag. Building pulls the two pinned images and runs no repository
code. pip comes with the Python image; uv is used for uv projects, pip for requirements files.

To bump: `docker buildx imagetools inspect python:3.12-slim-bookworm` (and ghcr.io/astral-sh/uv:<version>) and copy
the top-level Digest, then the full Python version the image reports (`python --version`).
"""

import hashlib
from dataclasses import dataclass

from ddra.sandbox.docker_runner import docker


@dataclass(frozen=True)
class PythonImage:
    minor: str  # "3.12"
    full: tuple[int, int, int]  # the patch release the pinned image ships, for requires-python
    base: str


PYTHON_IMAGES: dict[str, PythonImage] = {
    "3.11": PythonImage(
        "3.11",
        (3, 11, 18),
        "python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1",
    ),
    "3.12": PythonImage(
        "3.12",
        (3, 12, 16),
        "python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64",
    ),
    "3.13": PythonImage(
        "3.13",
        (3, 13, 18),
        "python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3",
    ),
    "3.14": PythonImage(
        "3.14",
        (3, 14, 11),
        "python:3.14-slim-bookworm@sha256:b295aff0442bf828c71e01c8e6f4eab2076635fd84acc31099132efda6baffb7",
    ),
}
SUPPORTED = tuple(PYTHON_IMAGES)  # lowest first: the lowest version requires-python allows is chosen
DEFAULT_PYTHON = "3.12"  # no requires-python anywhere (a plain requirements.txt project)
UV_VERSION = "0.13.13"
UV_IMAGE = f"ghcr.io/astral-sh/uv:{UV_VERSION}@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af"
BUILD_TIMEOUT_S = 900


# The build backend for the one kind of source build allowed (an sdist unchanged from base, built offline; see
# ecosystems.python.sdists): setuptools, pinned by version and wheel hash, in its own venv in the image.
BUILD_VENV = "/opt/ddra-build"
SETUPTOOLS = "setuptools==84.2.1 --hash=sha256:ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2"


class ImageBuildError(RuntimeError):
    pass


def dockerfile(minor: str) -> str:
    base = PYTHON_IMAGES[minor].base
    build = (
        f"RUN python -m venv {BUILD_VENV} && printf '%s\\n' '{SETUPTOOLS}' > /tmp/build.txt"
        f" && {BUILD_VENV}/bin/python -m pip install --no-cache-dir --disable-pip-version-check --isolated"
        " --require-hashes --only-binary=:all: --no-deps -r /tmp/build.txt && rm /tmp/build.txt\n"
    )
    return f"FROM {base}\nCOPY --from={UV_IMAGE} /uv /usr/local/bin/uv\n{build}"


def tag(minor: str) -> str:
    """Local tag of the run image: the version, uv's version and a hash of the Dockerfile (so of both pins)."""
    digest = hashlib.sha256(dockerfile(minor).encode()).hexdigest()[:12]
    return f"ddra-python:{minor}-uv{UV_VERSION}-{digest}"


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
