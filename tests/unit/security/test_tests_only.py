"""The note "this patch edits only files that look like tests" (security/tests_only.py):
when it is there, and that no gate returns it."""

import base64
import inspect
import json
from pathlib import Path

import pytest

from ddra.security import gates, tests_only
from ddra.security.risk_rules import Bump
from ddra.workflows import verify_steps

OLD, NEW = b"a\n", b"b\n"


@pytest.mark.parametrize(
    ("paths", "only"),
    [
        (["src/formatter/formatFunction.spec.js"], True),  # react-element-to-jsx-string 305
        (["src/test/_rules_to_consider.ts"], True),  # eslint-config-love 2178: a correct patch
        (["tests/test_a.py", "tests/conftest.py"], True),
        (["test/a.test.js", "src/a.js"], False),
        (["lib/run.js"], False),
        (["tests/test_a.py", "app/a.py"], False),
    ],
)
def test_the_note_needs_every_changed_file_to_be_a_test(paths: list[str], only: bool) -> None:
    found = tests_only.edited(dict.fromkeys(paths, OLD), dict.fromkeys(paths, NEW))
    assert found == (sorted(paths) if only else [])


def test_a_source_file_written_back_unchanged_does_not_count() -> None:
    base = {"src/a.js": OLD, "test/a.test.js": OLD}
    assert tests_only.edited(base, {"src/a.js": OLD, "test/a.test.js": NEW}) == ["test/a.test.js"]


def test_no_change_no_note() -> None:
    assert tests_only.edited({"test/a.test.js": OLD}, {"test/a.test.js": OLD}) == []


def test_a_source_file_that_calls_test_is_not_a_test() -> None:
    """borp 55 (lib/run.js): the content rule of patch_integrity calls it a test; the note must not."""
    runner = b"export function run() {\n  return test('x', () => {})\n}\n"
    assert tests_only.edited({"lib/run.js": runner}, {"lib/run.js": runner + b"\n"}) == []


def test_the_gates_step_records_the_note_and_no_finding(tmp_path: Path) -> None:
    pkg = json.dumps({"name": "x", "version": "1.0.0", "scripts": {"test": "node --test"}})
    lock = json.dumps({"name": "x", "version": "1.0.0", "lockfileVersion": 3, "packages": {"": {"name": "x"}}})
    (tmp_path / "package.json").write_text(pkg)
    (tmp_path / "package-lock.json").write_text(lock)
    test = tmp_path / "test" / "a.test.js"
    test.parent.mkdir()
    test.write_bytes(b"import { f } from '../a.js'\ntest('x', () => { f() })\n")
    new = b"import f from '../a.js'\ntest('x', () => { f() })\n"
    step = inspect.unwrap(verify_steps.gates_step)
    out = step(str(tmp_path), str(tmp_path), {"test/a.test.js": base64.b64encode(new).decode()}, [["p", "1.0", "2.0"]])
    assert out == {
        "findings": [],
        "where": [{"code": "patch_edits_only_tests", "path": "test/a.test.js", "lines": []}],
    }
    # The strict count (bench.run, ablate) uses gates.evaluate, which never returns the note.
    found = gates.evaluate(
        repo_dir=tmp_path,
        base_tree={"test/a.test.js": test.read_bytes()},
        patch={"test/a.test.js": new},
        bumps=[Bump("p", "1.0", "2.0")],
    )
    assert found == []
