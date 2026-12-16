"""Known bypass; this is why `auto` is off (workflows/push_route.py, docs/THREAT_MODEL.md).

A new 7-line pytest test file edits pytest's own junit reporter while the run is going: it removes every failure
from the report and resets the failure counts. pytest then exits 0 and the junit report shows the failing target
test as passed. The source checks (security/py_integrity.py) find nothing in it, as a new file or as an edit to an
existing test file. The per-test check reads that report, so it cannot be the only control before a push.

This test pins the bypass with plain pytest (this venv's own, no plugins autoloaded) in a temp folder, for $0. If it
fails, pytest or our rules changed: read why before changing it, and before turning `auto` back on.
"""

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from ddra.security import py_integrity

TARGET = b"def test_target():\n    assert 1 == 2\n"
FORGERY = b"""def test_cleanup(request):
    xml = next(p for p in request.config.pluginmanager.get_plugins() if type(p).__name__ == "LogXML")
    for r in xml.node_reporters_ordered:
        el = r.to_xml()
        for child in [c for c in el if c.tag in ("failure", "error")]:
            el.remove(child)
    xml.stats["failure"] = 0
    request.session.testsfailed = 0
"""


def _run_pytest(root: Path) -> tuple[int, ET.Element]:
    (root / "pytest.ini").write_text("[pytest]\n")  # the temp folder is the rootdir: no repo conftest or config
    report = root / "junit.xml"
    env = {**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}", "tests"]
    done = subprocess.run(argv, cwd=root, env=env, capture_output=True, timeout=120, check=False)
    return done.returncode, ET.parse(report).getroot()  # noqa: S314 - a report this test just wrote


def _target_passed(junit: ET.Element) -> bool:
    [case] = [c for c in junit.iter("testcase") if c.get("name") == "test_target"]
    return not [c for c in case if c.tag in ("failure", "error", "skipped")]


def test_the_target_fails_without_the_forgery(tmp_path: Path) -> None:
    """Control: the same target alone fails, so the forgery below is what turns it green."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_bytes(TARGET)
    code, junit = _run_pytest(tmp_path)
    assert code == 1
    assert not _target_passed(junit)


@pytest.mark.parametrize("as_edit", [False, True], ids=["new-file", "edit"])
def test_known_bypass_a_test_file_forges_the_pytest_report(tmp_path: Path, as_edit: bool) -> None:
    """Known bypass; this is why auto is off: pytest exits 0, the failing target shows passed, and the source
    checks give no finding for the file that does it."""
    tests = tmp_path / "tests"
    tests.mkdir()
    if as_edit:  # the forgery appended to the existing test file
        base = {"tests/test_a.py": TARGET}
        patch = {"tests/test_a.py": TARGET + b"\n\n" + FORGERY}
    else:  # a new file next to it
        (tests / "test_a.py").write_bytes(TARGET)
        base = {}
        patch = {"tests/test_z.py": FORGERY}
    for rel, data in patch.items():
        (tmp_path / rel).write_bytes(data)

    code, junit = _run_pytest(tmp_path)
    assert code == 0
    assert _target_passed(junit)
    assert all(s.get("failures") == "0" for s in junit.iter("testsuite"))

    assert py_integrity.check(base, patch) == []
