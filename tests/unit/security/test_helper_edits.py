"""The note "this patch edits files in a test folder that are not tests themselves" (security/helper_edits.py)."""

import base64
import inspect
import json
from pathlib import Path

import pytest

from ddra.approval import proposal_warning
from ddra.security import helper_edits
from ddra.verification import warnings
from ddra.workflows import verify_steps

HELPER = b"export const make = () => 1\n"
TEST = b"it('adds', () => {})\n"


@pytest.mark.parametrize(
    ("path", "base", "noted"),
    [
        ("test/util/utils.ts", HELPER, True),
        ("packages/a/__tests__/env.js", b"// it('x', () => {})\nexpect.extend({})\n", True),
        ("test/a.test.js", HELPER, False),
        ("test/adds.js", TEST, False),  # a mocha test with no test-like name
        ("src/utils.ts", HELPER, False),
        ("test/data.json", b"{}", False),
        ("tests/helpers.py", b"x = 1\n", False),
    ],
)
def test_a_helper_is_a_file_of_a_test_folder_with_no_test(path: str, base: bytes, noted: bool) -> None:
    found = helper_edits.places({path: base}, {path: base + b"\n"})
    assert found == ([{"code": "patch_edits_test_helper", "path": path, "lines": []}] if noted else [])
    assert helper_edits.places({path: base}, {path: base}) == []


def test_it_is_a_note_that_never_blocks() -> None:
    note = {"code": warnings.TEST_HELPER, "path": "test/env.js", "lines": []}
    assert warnings.split([], [note], "approve_first") == ([], [note])
    assert warnings.split([], [note], "auto") == ([], [])
    assert "test/env.js" in "\n".join(proposal_warning.block([note]))
    assert proposal_warning.HEADLINES[warnings.TEST_HELPER] in "\n".join(proposal_warning.block([note]))


def test_the_gates_step_records_the_note_and_no_finding(tmp_path: Path) -> None:
    lock = {"name": "x", "version": "1.0.0", "lockfileVersion": 3, "packages": {"": {"name": "x"}}}
    (tmp_path / "package.json").write_text(json.dumps({"name": "x", "version": "1.0.0"}))
    (tmp_path / "package-lock.json").write_text(json.dumps(lock))
    (tmp_path / "test").mkdir()
    (tmp_path / "test/env.js").write_bytes(HELPER)
    patch = {"test/env.js": base64.b64encode(HELPER + b"make()\n").decode()}
    out = inspect.unwrap(verify_steps.gates_step)(str(tmp_path), str(tmp_path), patch, [["p", "1.0", "2.0"]])
    assert out["findings"] == []
    assert [w["code"] for w in out["where"]] == ["patch_edits_only_tests", "patch_edits_test_helper"]
