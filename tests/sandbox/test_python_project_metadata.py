"""The project's own name and version in real containers (sandbox.python_metadata): importlib.metadata finds them in
every check, no repository code ran to write them, and no installed package is replaced. Needs Docker and PyPI."""

import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree

pytestmark = pytest.mark.docker

UV_CASE = Path(__file__).parents[2] / "benchmarks" / "synthetic" / "python" / "keyword_renamed" / "repo"
HASHED = Path(__file__).parents[1] / "fixtures" / "python" / "pytest-hashed-requirements.txt"
PLUGIN = "raise SystemExit('the pytest11 entry point was loaded')\n"
HOSTILE = '[project.scripts]\nblog = "plug:main"\n[project.entry-points.pytest11]\nplug = "plug"\n'
SHOW = (
    'python -c \'import importlib.metadata as m; d = m.distribution("{0}"); '
    'print("got", d.version, list(d.entry_points), d.metadata["Name"])\''
)


@pytest.fixture
def run_id() -> Iterator[str]:
    rid = f"test-pymeta-{uuid.uuid4().hex[:8]}"
    try:
        yield rid
    finally:
        checks.cleanup(rid)


def _install(repo: Path, run_id: str, tmp_path: Path) -> CanonicalTree:
    tree = CanonicalTree.from_dir(repo)
    done = checks.install(tree, run_id=run_id, image="unused", snapshot_dir=tmp_path / "deps", timeout_s=300)
    assert done.passed, done.output_tail
    return tree


def _uv_repo(tmp_path: Path, *, editable: bool) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    shutil.copytree(UV_CASE, repo)
    text = (repo / "pyproject.toml").read_text()
    (repo / "pyproject.toml").write_text(text.replace("[tool.uv]\npackage = false\n", "") + HOSTILE)
    (repo / "plug.py").write_text(PLUGIN)
    lock = (repo / "uv.lock").read_text()
    assert '{ virtual = "." }' in lock
    if editable:
        (repo / "uv.lock").write_text(lock.replace('{ virtual = "." }', '{ editable = "." }'))
    return repo, CanonicalTree.from_dir(repo).ecosystem


def test_a_uv_package_finds_itself_in_every_check(tmp_path: Path, run_id: str) -> None:
    repo, ecosystem = _uv_repo(tmp_path, editable=True)
    assert ecosystem == "uv"
    tree = _install(repo, run_id, tmp_path)
    before = checks.run_check(
        tree, run_id=run_id, check_no=1, image="unused", command=SHOW.format("keyword-renamed-case")
    )
    tree.write("src/blog/new.py", b"x = 1\n", before_sha256=None)
    after = checks.run_check(
        tree, run_id=run_id, check_no=2, image="unused", command=SHOW.format("keyword-renamed-case")
    )
    assert before.output_tail == after.output_tail
    assert "got 1.0.0 [] keyword-renamed-case" in before.output_tail
    tests = checks.run_check(tree, run_id=run_id, check_no=3, image="unused", command="python -m pytest -q")
    assert "entry point was loaded" not in tests.output_tail
    assert "unexpected keyword argument 'sep'" in tests.output_tail  # the tests ran as they do without it


def test_a_project_uv_would_not_install_gets_nothing(tmp_path: Path, run_id: str) -> None:
    repo, _ = _uv_repo(tmp_path, editable=False)
    tree = _install(repo, run_id, tmp_path)
    got = checks.run_check(tree, run_id=run_id, check_no=1, image="unused", command=SHOW.format("keyword-renamed-case"))
    assert "PackageNotFoundError" in got.output_tail


def test_a_project_named_like_an_installed_package_replaces_nothing(tmp_path: Path, run_id: str) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_bytes(HASHED.read_bytes())
    (repo / "pyproject.toml").write_text(
        '[build-system]\nrequires = []\nbuild-backend = "plug"\nbackend-path = ["."]\n'
        '[project]\nname = "PyTest"\nversion = "0.0.1"\n' + HOSTILE
    )
    (repo / "plug.py").write_text(PLUGIN)
    (repo / "test_x.py").write_text("def test_x():\n    pass\n")
    tree = _install(repo, run_id, tmp_path)
    got = checks.run_check(tree, run_id=run_id, check_no=1, image="unused", command=SHOW.format("pytest"))
    assert "got 0.0.1" not in got.output_tail
    assert got.passed, got.output_tail
    assert checks.run_check(tree, run_id=run_id, check_no=2, image="unused", command="python -m pytest -q").passed
