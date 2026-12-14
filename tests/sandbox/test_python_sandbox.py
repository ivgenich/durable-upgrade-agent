"""The Python install and test path in real containers: uv and pip installs through the PyPI-only proxy, tests with
no network, the site-packages snapshot, and a package with no wheel refused as needs_build. Needs Docker and PyPI."""

import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from ddra.ecosystems.python import sandbox as py_sandbox
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree, sha256

pytestmark = pytest.mark.docker

UV_CASE = Path(__file__).parents[2] / "benchmarks" / "synthetic" / "python" / "keyword_renamed" / "repo"
HASHED = Path(__file__).parents[1] / "fixtures" / "python" / "pytest-hashed-requirements.txt"
PYPI = {"pypi.org", "files.pythonhosted.org"}


@pytest.fixture
def run_id() -> Iterator[str]:
    rid = f"test-py-{uuid.uuid4().hex[:8]}"
    try:
        yield rid
    finally:
        checks.cleanup(rid)


def _install(tree: CanonicalTree, run_id: str, tmp_path: Path) -> checks.CheckResult:
    return checks.install(tree, run_id=run_id, image="unused", snapshot_dir=tmp_path / "deps", timeout_s=300)


def test_uv_project_installs_from_pypi_only_and_tests_run_offline(tmp_path: Path, run_id: str) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(UV_CASE, repo)
    (repo / "uv.toml").write_text('index-url = "https://pypi.evil.test/simple"\n')  # ignored, never reaches uv
    tree = CanonicalTree.from_dir(repo)
    assert tree.ecosystem == "uv"
    installed = _install(tree, run_id, tmp_path)
    assert installed.passed, installed.output_tail
    assert installed.egress
    assert {e.host for e in installed.egress} <= PYPI
    assert all(e.allowed for e in installed.egress)
    assert tree.deps_snapshot is not None
    assert (tree.deps_snapshot / "site-packages" / "pytest").is_dir()
    assert b"def pytest_addoption" in tree.read("site-packages/_pytest/main.py").content  # read_file reaches it

    before = checks.run_check(tree, run_id=run_id, check_no=1, image="unused", command="python -m pytest -q")
    assert before.exit_code == 1
    assert "unexpected keyword argument 'sep'" in before.output_tail
    fixed = tree.read("src/blog/urls.py").content.replace(b"sep=", b"separator=")
    tree.write("src/blog/urls.py", fixed, before_sha256=sha256(tree.read("src/blog/urls.py").content))
    after = checks.run_check(tree, run_id=run_id, check_no=2, image="unused", command="python -m pytest -q")
    assert after.passed, after.output_tail

    probe = "python -c \"import urllib.request as u; u.urlopen('https://pypi.org', timeout=5)\""
    offline = checks.run_check(tree, run_id=run_id, check_no=3, image="unused", command=probe)
    assert not offline.passed
    assert "URLError" in offline.output_tail or "Errno" in offline.output_tail
    whoami = "id -u; python -c 'import sys; print(sys.prefix)'"
    who = checks.run_check(tree, run_id=run_id, check_no=4, image="unused", command=whoami)
    assert who.output_tail.split() == ["10001", "/sandbox/venv"]


def test_pip_requirements_with_hashes_install_and_run(tmp_path: Path, run_id: str) -> None:
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "requirements.txt").write_bytes(HASHED.read_bytes())
    (repo / "pip.conf").write_text("[global]\nindex-url = https://pypi.evil.test/simple\n")
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "tests" / "test_calc.py").write_text(
        "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
    )
    tree = CanonicalTree.from_dir(repo)
    assert tree.ecosystem == "pip"
    installed = _install(tree, run_id, tmp_path)
    assert installed.passed, installed.output_tail
    assert {e.host for e in installed.egress} <= PYPI
    assert all(e.allowed for e in installed.egress)
    check = checks.run_check(tree, run_id=run_id, check_no=1, image="unused", command="python -m pytest -q")
    assert check.passed, check.output_tail
    assert "1 passed" in check.output_tail


def test_a_package_with_no_wheel_is_needs_build(tmp_path: Path, run_id: str) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("docopt==0.6.2\n")  # published as a source distribution only
    (repo / "test_x.py").write_text("def test_x():\n    pass\n")
    tree = CanonicalTree.from_dir(repo)
    installed = _install(tree, run_id, tmp_path)
    assert not installed.passed
    assert py_sandbox.needs_build(installed), installed.output_tail
    assert tree.deps_snapshot is None
