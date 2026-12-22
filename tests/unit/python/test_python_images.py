"""Which image tag and platform the Python sandbox builds; the Docker call is recorded, nothing is built."""

from types import SimpleNamespace
from typing import Any

import pytest

from ddra.ecosystems.python.images import tag
from ddra.sandbox import python_images


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    seen: list[list[str]] = []

    def docker(argv: list[str], **_: Any) -> SimpleNamespace:
        seen.append(argv)
        return SimpleNamespace(exit_code=int(argv[0] == "image"), timed_out=False, output="")

    monkeypatch.setattr(python_images, "docker", docker)
    return seen


def test_the_native_image_names_no_platform(calls: list[list[str]]) -> None:
    assert python_images.ensure("3.12") == tag("3.12")
    assert "--platform" not in calls[-1]


def test_an_emulated_image_has_its_own_tag_and_only_inside_the_block(calls: list[list[str]]) -> None:
    with python_images.emulated("linux/amd64"):
        assert python_images.ensure("3.12") == f"{tag('3.12')}-amd64"
        assert calls[-1][2:4] == ["--platform", "linux/amd64"]
    assert python_images.ensure("3.12") == tag("3.12")
    with pytest.raises(ValueError, match="platform must be one of"), python_images.emulated("windows"):
        pass
