"""L11: every image that runs repository code, our helpers or the database is pinned by digest, not by tag."""

import re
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


@pytest.mark.parametrize(
    "path", ["compose.yaml", ".github/workflows/ci.yml", ".github/workflows/nightly-kill-matrix.yml"]
)
def test_postgres_images_are_pinned_by_digest(path: str) -> None:
    images = re.findall(r"^\s*image:\s*(\S+)\s*$", (ROOT / path).read_text(), re.MULTILINE)
    assert images
    assert all(PINNED.fullmatch(i) for i in images), images
