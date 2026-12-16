"""Which patch paths hold tests the run collected, whatever their names (for the auto rule, auto_rule.precheck).

security/pristine.py decides by path name. The head's config can collect tests from other files too: doctests in
source (`--doctest-modules`), a custom `python_files` (`tests.py`, `check_*.py`). An edit to such a file is an edit
to a test, and the test keeps its id. So a patch that touches any file the base run collected a test from goes to a
person, and so does a patched file whose new text has a doctest prompt (`>>>`).

A junit test id is `<classname>::<name>`, and pytest makes the classname from the file path relative to the
rootdir: `tests/test_a.py::TestX::test_y` gives `tests.test_a.TestX`, and a doctest in `src/calc.py` gives
`src.calc`. A path matches an id when any dotted tail of the path (`src.calc`, then `calc`) is the classname or
starts it, followed by a dot. Matching tails too covers a rootdir below the repo root. It can match a file that
held no test (a module named like a test class); such a run goes to a person, which fails closed.
"""

import base64
import binascii
from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath

DOCTEST_PROMPT = b">>>"


def dotted_tails(path: str) -> list[str]:
    """`src/pkg/calc.py` -> ["src.pkg.calc", "pkg.calc", "calc"]; `pkg/__init__.py` also gives "pkg"."""
    pure = PurePosixPath(path)
    if pure.suffix != ".py":
        return []
    parts = [*pure.parts[:-1], pure.stem]
    tails = [".".join(parts[i:]) for i in range(len(parts))]
    if pure.stem == "__init__" and len(parts) > 1:
        tails += [".".join(parts[i:-1]) for i in range(len(parts) - 1)]
    return tails


def _classname(test_id: str) -> str:
    return test_id.split("::", 1)[0]


def touched(paths: Iterable[str], report: Mapping[str, str] | None, skip: Iterable[str] = ()) -> list[str]:
    """The patch paths a test in `report` came from (ids in `skip`, such as the runner key, are not tests)."""
    if not report:
        return []
    names = {_classname(t) for t in report if t not in set(skip)}
    return sorted(
        p for p in paths if any(n == tail or n.startswith(tail + ".") for tail in dotted_tails(p) for n in names)
    )


def doctests(patch_b64: Mapping[str, str]) -> list[str]:
    """The patched .py files whose new text has a doctest prompt; one that does not decode counts too."""
    found = []
    for path, data in patch_b64.items():
        if not path.endswith(".py"):
            continue
        try:
            text = base64.b64decode(data, validate=True)
        except binascii.Error, ValueError:
            found.append(path)
            continue
        if DOCTEST_PROMPT in text:
            found.append(path)
    return sorted(found)
