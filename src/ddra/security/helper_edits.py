"""A note for the approver: the patch edits a file of a test folder that is not a test itself, so tests may load it.

A setup file can replace `expect`, and then every test passes. The npm write rule refuses the files that a runner
config names (ecosystems/npm/config_refs.py), but that search reads text and cannot be complete. This note does not
depend on it: a JS or TS file in a test folder (js_source.TEST_DIRS), with no test-like name and no `describe`,
`it` or `test` call on the base branch.

A note, never a finding, like security/tests_only.py: a correct patch may edit a helper too. A helper outside a test
folder gets no note, nor does a source file that tests import: most tests import source files, so it would say
nothing.
"""

from collections.abc import Mapping

from ddra.security import js_source
from ddra.verification.warnings import TEST_HELPER


def is_helper(path: str, base: bytes) -> bool:
    if not js_source.is_test_file(path) or js_source.is_test_name(path):
        return False
    return not js_source.has_test_calls(js_source.code_only(js_source.decode(base)))


def places(base: Mapping[str, bytes], patch: Mapping[str, bytes]) -> list[dict[str, object]]:
    """The helpers the patch changes, as entries for the proposal warning."""
    changed = sorted(p for p, new in patch.items() if base.get(p) != new)
    return [{"code": TEST_HELPER, "path": p, "lines": []} for p in changed if is_helper(p, base.get(p, b""))]
