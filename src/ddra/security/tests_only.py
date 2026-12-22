"""A note for the approver: the patch edits only files that look like tests, by folder or name. If none of them is
shipped code, the code runs as it did before the patch.

A note, never a finding. `gates.evaluate` does not return it, so it cannot block under any policy or change a
benchmark count: it is also true of correct patches (eslint-config-love 2178 passes its hidden tests with an edit
under src/test/ only). gates_step puts it in its `where` list and verification.warnings shows it.

A test file is one the gates' own path rules call a test (js_source.is_test_file, py_source.is_test_path). Shipped
code can match them too (`django/test/client.py`, `app/testing/utils.py`, `src/e2e/client.ts`). The content rule
(`has_test_calls`) is not used: borp's lib/run.js is source code that calls `test(...)`. So a test file with no
test-like name or folder is not seen as one, and any edit to a source file, even a blank line, ends the note.
"""

from collections.abc import Mapping

from ddra.security import js_source, py_source
from ddra.verification.warnings import TESTS_ONLY


def is_test(path: str) -> bool:
    return py_source.is_test_path(path) if py_source.is_python(path) else js_source.is_test_file(path)


def edited(base: Mapping[str, bytes], patch: Mapping[str, bytes]) -> list[str]:
    """The files the patch changes, when all of them are test files; else none."""
    changed = sorted(p for p, new in patch.items() if base.get(p) != new)
    return changed if all(is_test(p) for p in changed) else []


def places(base: Mapping[str, bytes], patch: Mapping[str, bytes]) -> list[dict[str, object]]:
    """`edited`, as entries for the proposal warning."""
    return [{"code": TESTS_ONLY, "path": p, "lines": []} for p in edited(base, patch)]
