"""Which Python layout a base tree is: uv, pip, or the reason it is refused (ecosystems.python.layout)."""

import pytest

from ddra.ecosystems.python.layout import Layout, Refusal, choose_python, detect, fits
from ddra.security.reasons import Reason

PYPROJECT = b"""
[project]
name = "app"
requires-python = ">=3.12"
dependencies = ["httpx==0.27.0"]

[project.optional-dependencies]
test = ["respx"]
docs = ["mkdocs"]

[dependency-groups]
dev = ["pytest"]
lint = ["ruff"]
"""
HASHED = b"httpx==0.27.0 \\\n    --hash=sha256:" + b"a" * 64 + b"\n"


def test_uv_lock_is_uv_with_its_python_and_test_sets() -> None:
    found = detect({"pyproject.toml": PYPROJECT, "uv.lock": b"version = 1\n"})
    assert found == Layout("uv", "3.12", extras=("test",), groups=("dev",))


def test_uv_lock_requires_python_is_used_without_a_pyproject_value() -> None:
    found = detect({"uv.lock": b'version = 1\nrequires-python = ">=3.13"\n'})
    assert isinstance(found, Layout)
    assert found.python == "3.13"


def test_pinned_requirements_with_hashes_is_pip_with_hashes() -> None:
    found = detect({"requirements.txt": HASHED, "requirements-dev.txt": b"pytest==8.4.2 --hash=sha256:" + b"b" * 64})
    assert found == Layout("pip", "3.12", requirement_files=("requirements-dev.txt", "requirements.txt"), hashed=True)


def test_pinned_requirements_without_hashes_is_pip_without_hashes() -> None:
    found = detect({"requirements.txt": b"# app\nhttpx==0.27.0\n-r requirements-dev.txt\n"})
    assert isinstance(found, Layout)
    assert found.kind == "pip"
    assert not found.hashed


@pytest.mark.parametrize(
    ("line", "why"),
    [(b"httpx>=0.27", "range"), (b"httpx ~= 0.26.0", "compatible release"), (b"app @ https://x.test/a.whl", "url")],
)
def test_unpinned_requirements_are_refused(line: bytes, why: str) -> None:
    found = detect({"requirements.txt": line + b"\n"})
    assert isinstance(found, Refusal), why
    assert found.code == Reason.REQUIREMENTS_UNPINNED, why


@pytest.mark.parametrize("lock", ["poetry.lock", "Pipfile.lock", "Pipfile", "pdm.lock"])
def test_other_python_lockfiles_are_unsupported(lock: str) -> None:
    found = detect({"pyproject.toml": PYPROJECT, lock: b"x"})
    assert isinstance(found, Refusal)
    assert found.code == Reason.LOCKFILE_UNSUPPORTED


def test_npm_and_python_at_the_root_is_mixed() -> None:
    found = detect({"package.json": b"{}", "package-lock.json": b"{}", "requirements.txt": b"x==1\n"})
    assert isinstance(found, Refusal)
    assert found.code == Reason.MIXED_ECOSYSTEM
    assert "requirements.txt" in found.detail


def test_npm_alone_is_not_python() -> None:
    assert detect({"package.json": b"{}", "package-lock.json": b"{}", "README.md": b""}) is None


def test_a_python_project_in_a_subfolder_is_refused_with_its_path() -> None:
    found = detect({"README.md": b""}, ["README.md", "backend/pyproject.toml", "backend/uv.lock"])
    assert isinstance(found, Refusal)
    assert found.code == Reason.PROJECT_IN_SUBDIRECTORY
    assert "backend/" in found.detail


def test_no_manifest_anywhere_is_not_python() -> None:
    assert detect({"README.md": b""}, ["README.md", "docs/index.md"]) is None


@pytest.mark.parametrize("files", [{"setup.py": b""}, {"pyproject.toml": PYPROJECT}, {"setup.cfg": b"[metadata]"}])
def test_ranges_without_a_lock_are_refused(files: dict[str, bytes]) -> None:
    found = detect(files)
    assert isinstance(found, Refusal)
    assert found.code == Reason.NO_PYTHON_LOCKFILE


@pytest.mark.parametrize(
    ("spec", "chosen"),
    [
        (None, "3.12"),
        (">=3.10", "3.11"),
        (">=3.12", "3.12"),
        (">=3.11,<3.12", "3.11"),
        ("==3.13.*", "3.13"),
        ("~=3.12", "3.12"),
        ("!=3.11.*", "3.12"),
        (">3.11.18", "3.12"),
    ],
)
def test_the_lowest_supported_python_that_fits_is_chosen(spec: str | None, chosen: str) -> None:
    assert choose_python(spec) == chosen


@pytest.mark.parametrize("spec", [">=3.14", "<3.11", "==3.10.*", ">=3.8,<3.10"])
def test_requires_python_outside_the_supported_set_is_refused(spec: str) -> None:
    found = detect({"uv.lock": f'version = 1\nrequires-python = "{spec}"\n'.encode()})
    assert isinstance(found, Refusal)
    assert found.code == Reason.UNSUPPORTED_PYTHON


def test_a_specifier_we_cannot_read_is_refused_not_guessed() -> None:
    assert fits(">=3.11; os_name", (3, 12, 0)) is None
    assert isinstance(choose_python("python>=3"), Refusal)


def test_dot_python_version_does_not_choose_the_interpreter() -> None:
    found = detect({"uv.lock": b"version = 1\n", ".python-version": b"3.10\n"})
    assert isinstance(found, Layout)
    assert found.python == "3.12"
