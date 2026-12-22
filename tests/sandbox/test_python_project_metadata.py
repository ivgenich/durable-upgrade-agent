"""The project's own name and version in real containers (sandbox.python_metadata): importlib.metadata finds them in
every check, no repository code ran to write them, and no installed package is replaced. Needs Docker and PyPI."""

import json
import shlex
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from ddra.ecosystems.python import images
from ddra.ecosystems.python.project_metadata import UNKNOWN_VERSION, WRITE_FAILED_MARK, WRITE_SCRIPT
from ddra.sandbox import checks, python_images, python_metadata
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import RunSpec, resource_name, run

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


ODD_VENV = r"""
set -e
site=$(python3 -c 'import sys; print("/tmp/v/lib/python%d.%d/site-packages" % sys.version_info[:2])')
mkdir -p "$site/latin-1.dist-info" "$site/nameless-1.dist-info" /tmp/v/lib/python3.1/site-packages
printf 'Name: latin\nVersion: 1\nAuthor: Jos\351\n' > "$site/latin-1.dist-info/METADATA"
printf 'Version: 1\n' > "$site/nameless-1.dist-info/METADATA"
python3 -I -c @SCRIPT@ /tmp/v
cat "$site/my_app-0.0.0+ddra.unknown.dist-info/METADATA"
ls /tmp/v/lib/python3.1/site-packages | wc -l
"""


@pytest.mark.parametrize("minor", images.SUPPORTED)
def test_the_script_takes_odd_packages_on_every_image(minor: str, run_id: str) -> None:
    done = run(
        RunSpec(
            name=resource_name(run_id, "odd"),
            image=python_images.ensure(minor),
            mounts=(),
            script=ODD_VENV.replace("@SCRIPT@", shlex.quote(WRITE_SCRIPT)),
            timeout_s=60,
            network="none",
            run_id=run_id,
            env=(("DDRA_METADATA", json.dumps(["my-app", UNKNOWN_VERSION])),),
            workdir="/tmp",  # noqa: S108
        )
    )
    assert done.exit_code == 0, done.output
    *metadata, others = done.output.splitlines()
    assert metadata == ["Metadata-Version: 2.1", "Name: my-app", "Version: 0.0.0+ddra.unknown"]
    assert others.strip() == "0"


def test_a_write_that_times_out_fails_the_install(tmp_path: Path, run_id: str, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _ = _uv_repo(tmp_path, editable=True)
    monkeypatch.setattr(python_metadata, "WRITE_SCRIPT", "import time; time.sleep(60)")
    monkeypatch.setattr(python_metadata, "TIMEOUT_S", 2)
    tree = CanonicalTree.from_dir(repo)
    done = checks.install(tree, run_id=run_id, image="unused", snapshot_dir=tmp_path / "deps", timeout_s=300)
    assert (done.passed, done.timed_out, tree.deps_snapshot) == (False, True, None)
    assert WRITE_FAILED_MARK in done.output_tail
