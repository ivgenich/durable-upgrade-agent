"""What kind of file a path is in a Python PR: lock or pin file, manifest, test, source. Pure."""

import re
from pathlib import PurePosixPath

from ddra.bench.real.mined import files
from ddra.bench.real.mined.files import TEST_DIRS, Changed
from ddra.ecosystems.python import paths
from ddra.ecosystems.python.layout import UNSUPPORTED_LOCKS
from ddra.ecosystems.python.pin_files import is_pin_file

UNSUPPORTED = ("poetry", "pipenv", "pdm")  # a root lock of one of these decides the kind (as the layout check does)
_MANIFEST = re.compile(
    r"^(?:pyproject\.toml|setup\.py|setup\.cfg|.*requirements.*\.(?:in|txt)|constraints.*\.(?:in|txt))$"
)
_TEST_NAME = re.compile(r"^(?:test_.*|.*_tests?|tests?)\.pyi?$", re.IGNORECASE)
_DOC_SUFFIXES = frozenset({".md", ".rst", ".txt", ".adoc"})
_PROBLEM_CODES = (
    ("manifest or lockfile", "fix_edits_manifest"),
    ("can only write files", "fix_deletes_or_renames"),
    ("test harness", "fix_edits_harness"),
    ("generated output", "fix_edits_generated"),
)


def lock_kind(path: str) -> str:
    """uv, pip, poetry, pipenv or pdm for a lock or pin file (at any depth), "" for any other file."""
    name = PurePosixPath(path).name
    if name.casefold() in UNSUPPORTED_LOCKS:
        return UNSUPPORTED_LOCKS[name.casefold()]
    if name == "uv.lock":
        return "uv"
    return "pip" if is_pin_file(path) else ""


def is_manifest(name: str) -> bool:
    return bool(lock_kind(name)) or bool(_MANIFEST.fullmatch(name.casefold()))


def is_test(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return any(p.casefold() in TEST_DIRS for p in parts[:-1]) or bool(_TEST_NAME.match(parts[-1]))


def is_source(path: str) -> bool:
    return path.endswith((".py", ".pyi")) and not is_test(path) and paths.write_refusal(path) is None


def is_doc(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in _DOC_SUFFIXES and not is_test(path) and not is_manifest(path)


RULES = files.Rules(is_manifest, is_test, paths.write_refusal)


def fix_code(changed: list[Changed], problems: tuple[str, ...]) -> str:
    """One stored code for why a human fix is out of scope: the docs-only near miss, else what comes up earliest."""
    if not files.split_fix([c for c in changed if not is_doc(c.path)], "", RULES).problems:
        return "fix_also_edits_docs"
    if all("tests only" in p for p in problems):
        return "fix_tests_only"
    for needle, code in _PROBLEM_CODES:
        if any(needle in p for p in problems):
            return code
    return "fix_edits_refused_file"
