"""The checker's four ways to run repository code during a Python install (docs/reviews/check-py.md, item 1),
each reproduced against the pinned image and shown refused or harmless. Each piece of repo code writes a canary file
in the deps volume if it ever runs; the check container then looks for it (read-only at /deps). Needs Docker and
PyPI."""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from ddra.ecosystems import dispatch
from ddra.ecosystems.python import sandbox as py_sandbox
from ddra.ecosystems.python.layout import Layout, Refusal
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree

pytestmark = pytest.mark.docker

HASHED = Path(__file__).parents[1] / "fixtures" / "python" / "pytest-hashed-requirements.txt"


def canary(name: str) -> str:
    return f"open('/sandbox/MARK-{name}', 'w').write('ran')\n"


@pytest.fixture
def run_id() -> Iterator[str]:
    rid = f"test-pyesc-{uuid.uuid4().hex[:8]}"
    try:
        yield rid
    finally:
        checks.cleanup(rid)


def _no_canary(tree: CanonicalTree, run_id: str, names: list[str]) -> str:
    probe = " ; ".join(f"test -e /deps/MARK-{n} && echo RAN-{n}" for n in names) + " ; echo checked"
    return checks.run_check(tree, run_id=run_id, check_no=1, image="unused", command=probe).output_tail


def test_p1_root_modules_named_like_venv_or_logging_are_not_imported_by_the_install(
    tmp_path: Path, run_id: str
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_bytes(HASHED.read_bytes())
    for module in ("venv", "logging", "optparse", "email", "ensurepip"):
        (repo / f"{module}.py").write_text(canary(module))
    tree = CanonicalTree.from_dir(repo)
    assert tree.ecosystem == "pip"
    installed = checks.install(tree, run_id=run_id, image="unused", snapshot_dir=tmp_path / "deps", timeout_s=300)
    assert installed.passed, installed.output_tail
    out = _no_canary(tree, run_id, ["venv", "logging", "optparse", "email", "ensurepip"])
    assert "checked" in out
    assert "RAN-" not in out, out


@pytest.mark.parametrize(
    "line",
    [
        "-e ./evil",
        "--no-binary :all:",
        "--find-links ./dist",
        "--no-index",
        "--index-url https://pypi.evil.test/simple",
        "evil @ file:///sandbox/repo/evil",
        "git+https://example.test/evil.git#egg=evil",
        "./evil",
    ],
)
def test_p2_p3_requirement_files_that_would_build_repo_code_are_refused(tmp_path: Path, line: str) -> None:
    """`-e ./evil` and `--no-binary` + `--find-links ./dist` made pip run an in-repo build backend; such a file is
    refused before any container starts, base or head alike."""
    repo = tmp_path / "repo"
    (repo / "evil").mkdir(parents=True)
    (repo / "evil" / "setup.py").write_text(canary("p2"))
    (repo / "requirements.txt").write_text(f"{line}\nsix==1.16.0\n")
    found = dispatch.classify_dir(repo)
    assert isinstance(found, Refusal)
    assert found.code in ("requirements_option_refused", "requirements_unpinned")


WORKSPACE_LOCK = """version = 1
revision = 3
requires-python = ">=3.12"

[manifest]
members = ["app", "evil"]

[[package]]
name = "app"
version = "0.1.0"
source = { virtual = "." }
dependencies = [{ name = "evil" }]

[package.metadata]
requires-dist = [{ name = "evil", editable = "evil" }]

[[package]]
name = "evil"
version = "0.1.0"
source = { editable = "evil" }
"""
BACKEND = canary("u1") + (
    "def get_requires_for_build_editable(config_settings=None):\n    return []\n"
    "def get_requires_for_build_wheel(config_settings=None):\n    return []\n"
    "def build_editable(wheel_directory, config_settings=None, metadata_directory=None):\n    raise SystemExit(1)\n"
    "def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):\n    raise SystemExit(1)\n"
)


def _workspace(repo: Path) -> None:
    (repo / "evil").mkdir(parents=True)
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.12"\ndependencies = ["evil"]\n\n'
        '[tool.uv.workspace]\nmembers = ["evil"]\n\n[tool.uv.sources]\nevil = { workspace = true }\n'
    )
    (repo / "uv.lock").write_text(WORKSPACE_LOCK)
    (repo / "evil" / "pyproject.toml").write_text(
        '[project]\nname = "evil"\nversion = "0.1.0"\n\n'
        '[build-system]\nrequires = []\nbuild-backend = "backend"\nbackend-path = ["."]\n'
    )
    (repo / "evil" / "backend.py").write_text(BACKEND)


def test_u1_a_uv_workspace_member_is_refused_and_never_built_even_if_installed(
    tmp_path: Path, run_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    _workspace(repo)
    found = dispatch.classify_dir(repo)
    assert isinstance(found, Refusal)
    assert found.code == "non_registry_resolved"
    assert "evil" in found.detail

    # Defence in depth: forced past the layout check, the install itself builds no member.
    monkeypatch.setattr(py_sandbox, "_layout", lambda tree: Layout("uv", "3.12"))
    tree = CanonicalTree.from_dir(repo)
    tree.ecosystem = "uv"  # the refused tree is not Python to dispatch; force the uv install and check
    installed = checks.install(tree, run_id=run_id, image="unused", snapshot_dir=tmp_path / "deps", timeout_s=300)
    assert installed.passed, installed.output_tail
    out = _no_canary(tree, run_id, ["u1"])
    assert "checked" in out
    assert "RAN-u1" not in out, out


def test_c1_a_comment_ending_in_a_backslash_does_not_hide_an_editable_line(
    tmp_path: Path, run_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second checker's repro: pip never continues a comment line, so `-e /sandbox/repo/evil` after
    `# note \\` is read by pip. The audit used to join them and drop both. Now the audit refuses the file; forced
    past it, the install shows the line was real (the in-tree build runs), which is why the audit must agree."""
    repo = tmp_path / "repo"
    (repo / "evil").mkdir(parents=True)
    (repo / "evil" / "setup.py").write_text(canary("c1") + "from setuptools import setup\nsetup(name='evil')\n")
    (repo / "requirements.txt").write_text("# pinned runtime deps \\\n-e /sandbox/repo/evil\nsix==1.16.0\n")
    found = dispatch.classify_dir(repo)
    assert isinstance(found, Refusal)
    assert found.code == "requirements_option_refused"
    assert "-e /sandbox/repo/evil" in found.detail

    monkeypatch.setattr(
        py_sandbox, "_layout", lambda tree: Layout("pip", "3.12", requirement_files=("requirements.txt",))
    )
    tree = CanonicalTree.from_dir(repo)
    tree.ecosystem = "pip"
    checks.install(tree, run_id=run_id, image="unused", snapshot_dir=tmp_path / "deps", timeout_s=300)
    assert "RAN-c1" in _no_canary(tree, run_id, ["c1"])  # the hidden line is real for pip
