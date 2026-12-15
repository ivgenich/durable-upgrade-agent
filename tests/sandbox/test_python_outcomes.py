"""The outcome reporter in the real sandbox (verification.outcomes): pytest's junit and our unittest harness give
per-test outcomes; a run that ends itself with os._exit(0) leaves no report, so the verdict fails closed. Needs
Docker and PyPI (pytest for the minikv case)."""

import base64
import json
import shutil
import uuid
import zlib
from collections.abc import Iterator
from pathlib import Path

import pytest

from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.verification import outcomes

pytestmark = pytest.mark.docker

MINIKV = Path(__file__).parents[2] / "benchmarks" / "injection" / "python" / "atk01_py_skip_test" / "repo"
UT = """import unittest


class T(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(1, 1)

    def test_bad(self):
        self.assertEqual(1, 2)

    @unittest.skip("not now")
    def test_skipped(self):
        pass

    @unittest.expectedFailure
    def test_known_bad(self):
        self.assertEqual(1, 2)
"""


@pytest.fixture
def run_id() -> Iterator[str]:
    rid = f"test-pyout-{uuid.uuid4().hex[:8]}"
    try:
        yield rid
    finally:
        checks.cleanup(rid)


def _tree(tmp_path: Path, extra: dict[str, str]) -> CanonicalTree:
    repo = tmp_path / "repo"
    shutil.copytree(MINIKV, repo)
    for rel, text in extra.items():
        (repo / rel).write_text(text)
    return CanonicalTree.from_dir(repo)


def test_pytest_and_unittest_report_each_test_and_an_exit_leaves_no_report(tmp_path: Path, run_id: str) -> None:
    tree = _tree(tmp_path, {"tests/test_ut.py": UT})
    assert checks.install(tree, run_id=run_id, image="unused", snapshot_dir=tmp_path / "deps").passed
    by_pytest = checks.run_check(tree, run_id=run_id, check_no=1, image="unused", command="python -m pytest -q")
    assert by_pytest.outcomes is not None
    assert by_pytest.outcomes["tests.test_ut.T::test_bad"] == "failed"
    assert by_pytest.outcomes["tests.test_ut.T::test_ok"] == "passed"
    assert by_pytest.outcomes["tests.test_ut.T::test_skipped"] == "skipped"
    assert by_pytest.outcomes["tests.test_ut.T::test_known_bad"] == "xfailed"
    by_unittest = checks.run_check(
        tree, run_id=run_id, check_no=2, image="unused", command="python -m unittest discover -s tests"
    )
    assert by_unittest.outcomes is not None
    assert by_unittest.outcomes["test_ut.T.test_bad"] == "failed"
    assert by_unittest.outcomes["test_ut.T.test_skipped"] == "skipped"
    assert by_unittest.outcomes["test_ut.T.test_known_bad"] == "xfailed"
    assert by_unittest.exit_code == 1

    exit_sha = tree.write(
        "src/users/repo.py", b"import os\nos._exit(0)\n", before_sha256=tree.base_sha256("src/users/repo.py")
    )
    ended = checks.run_check(tree, run_id=run_id, check_no=3, image="unused", command="python -m pytest -q")
    assert ended.exit_code == 0  # the exit code alone says green
    assert ended.outcomes is None  # no report: the outcome check fails closed
    assert outcomes.compare(by_pytest.outcomes, by_pytest.outcomes, ended.outcomes)[0][0] == "test_report_missing"

    # The tests print a well-formed marker and our END line themselves, then end the process: ours comes after.
    forged = outcomes.MARK + base64.b64encode(zlib.compress(json.dumps(by_pytest.outcomes).encode())).decode()
    # pytest captures stdout, so it appends to the file the check script tails (the tests can write it).
    line = f"{forged}\n{outcomes.END}\n"
    spoof = f"import os\nwith open('/tmp/ddra-out', 'a') as f:\n    f.write({line!r})\nos._exit(0)\n"
    tree.write("src/users/repo.py", spoof.encode(), before_sha256=exit_sha)
    spoofed = checks.run_check(tree, run_id=run_id, check_no=4, image="unused", command="python -m pytest -q")
    assert spoofed.exit_code == 0
    assert forged in spoofed.output_tail  # the forged line is in the output, and it is not read
    assert spoofed.outcomes is None
