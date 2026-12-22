"""L11: every image that runs repository code, our helpers or the database is pinned by digest, not by tag."""

import re
from dataclasses import fields
from pathlib import Path

import pytest

from ddra.core.images import NODE_IMAGE
from ddra.sandbox.docker_runner import HELPER_IMAGE
from ddra.sandbox.egress_proxy import PROXY_IMAGE

ROOT = Path(__file__).resolve().parents[2]
PINNED = re.compile(r"^[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}$")


@pytest.mark.parametrize("image", [NODE_IMAGE, HELPER_IMAGE, PROXY_IMAGE])
def test_code_images_are_pinned_by_digest(image: str) -> None:
    assert PINNED.fullmatch(image), image


POSTGRES_FILES = [
    "compose.yaml",
    "deploy/compose/compose.yaml",
    "deploy/linux/postgres/compose.yaml",
    ".github/workflows/ci.yml",
    ".github/workflows/nightly-kill-matrix.yml",
]


@pytest.mark.parametrize(
    "path", ["compose.yaml", ".github/workflows/ci.yml", ".github/workflows/nightly-kill-matrix.yml"]
)
def test_postgres_images_are_pinned_by_digest(path: str) -> None:
    images = re.findall(r"^\s*image:\s*(\S+)\s*$", (ROOT / path).read_text(), re.MULTILINE)
    assert images
    assert all(PINNED.fullmatch(i) for i in images), images


def test_every_postgres_image_has_the_same_digest() -> None:
    """Some files use Docker Hub's name and some Google's mirror, so only the digests can be compared. Dependabot does
    not change them all in one PR: edit the others by hand (CONTRIBUTING.md)."""
    files = [ROOT / "compose.yaml", *(ROOT / "deploy").rglob("*.y*ml"), *(ROOT / ".github/workflows").glob("*.y*ml")]
    found = {
        f.relative_to(ROOT).as_posix(): re.findall(r"^\s*image:\s*\S*\bpostgres[:@](\S+)", f.read_text(), re.MULTILINE)
        for f in files
    }
    found = {path: images for path, images in found.items() if images}
    assert set(found) >= set(POSTGRES_FILES)
    digests = {path: {image.rpartition("sha256:")[2] for image in images} for path, images in found.items()}
    assert len(set().union(*digests.values())) == 1, digests


def test_the_runtime_default_image_is_the_pinned_one() -> None:
    from ddra.workflows.runtime import Runtime

    image = next(f.default for f in fields(Runtime) if f.name == "image")
    assert image == NODE_IMAGE


def test_every_input_of_the_service_image_is_pinned_by_digest() -> None:
    text = (ROOT / "deploy" / "image" / "Dockerfile").read_text()
    images = re.findall(r"^FROM\s+(?:--\S+\s+)*(\S+)", text, re.MULTILINE)
    assert images
    assert all(PINNED.fullmatch(i) for i in images), images
    # A frontend named by tag is code that builds the image; `COPY --from` may name an image as well as a stage.
    frontends = re.findall(r"^#\s*syntax\s*=\s*(\S+)", text, re.MULTILINE | re.IGNORECASE)
    assert all(PINNED.fullmatch(f) for f in frontends), frontends
    stages = set(re.findall(r"^FROM\s+.*\sAS\s+(\S+)", text, re.MULTILINE))
    assert set(re.findall(r"--from=(\S+)", text)) <= stages
