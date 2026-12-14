"""Building an sdist that is unchanged from base (ecosystems.python.sdists): fetched by hash through the proxy,
built in a container with no network, installed offline. docopt 0.6.2 has no wheel on PyPI. Needs Docker and PyPI.
Without the allowed pin, the same install stops as needs_build: nothing is built that preflight did not allow."""

import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from ddra.ecosystems.python import sandbox as py_sandbox
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree

pytestmark = pytest.mark.docker

CASE = Path(__file__).parents[2] / "benchmarks" / "synthetic" / "python" / "configured_requirements_bump" / "repo"
DOCOPT = [["docopt", "0.6.2", ["sha256:49b3a825280bd66b3aa83585ef59c4a8c82f2c8a522dbe754a8bc8d08c85c491"], ""]]
PROBE = "python -I -c 'import docopt, packaging; print(\"have\", docopt.__version__, packaging.__version__)'"


@pytest.fixture
def run_id() -> Iterator[str]:
    rid = f"test-pysd-{uuid.uuid4().hex[:8]}"
    try:
        yield rid
    finally:
        checks.cleanup(rid)


def _tree(tmp_path: Path, uv: bool) -> CanonicalTree:
    repo = tmp_path / "repo"
    shutil.copytree(CASE, repo)
    if uv:  # the same project, installed from its uv.lock instead of the configured requirements
        (repo / ".github" / "ddra.toml").write_text(
            '[install]\nuv_lock = true\n[test]\ncommand = ["python", "-m", "unittest"]\n'
        )
    return CanonicalTree.from_dir(repo)


@pytest.mark.parametrize("uv", [False, True], ids=["pip", "uv"])
def test_an_allowed_sdist_is_built_offline_and_installed(tmp_path: Path, run_id: str, uv: bool) -> None:
    tree = _tree(tmp_path, uv)
    assert tree.ecosystem == ("uv" if uv else "pip")
    done = checks.install_run(tree, run_id=run_id, image="unused", snapshot_dir=tmp_path / "deps", sdists=DOCOPT)
    assert done.passed, done.output_tail
    out = checks.run_check(tree, run_id=run_id, check_no=1, image="unused", command=PROBE).output_tail
    assert f"have 0.6.2 {'21.3' if uv else '22.0'}" in out, out


def test_without_the_pin_the_install_stops_as_needs_build(tmp_path: Path, run_id: str) -> None:
    tree = _tree(tmp_path, uv=False)
    done = checks.install(tree, run_id=run_id, image="unused", snapshot_dir=tmp_path / "deps")
    assert not done.passed
    assert py_sandbox.NEEDS_BUILD_MARK in done.output_tail
