"""Sort the files a human fix changes into hidden tests and source, and say why a fix is out of scope.

Hidden tests: any file under a test folder, or named like a test (`a.test.ts`, `a_spec.js`, a root `test.js`).
Source: everything else, which must be a file our agent may write (the sandbox write allowlist), outside generated
folders. Manifests, lockfiles, CI and config are never allowed, and a fix may not delete or rename a file.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from ddra.bench.real.scope import MANIFEST_NAMES, inside, strip
from ddra.core.path_policy import write_refusal

TEST_DIRS = frozenset({"test", "tests", "__tests__", "spec", "specs", "__snapshots__", "__fixtures__"})
GENERATED_DIRS = frozenset({"dist", "dst", "build", "out", "coverage", "node_modules"})
# Hidden test data the write allowlist refuses only for its type (fixtures and snapshots), not as a harness file.
_DATA_SUFFIXES = frozenset({".snap", ".json", ".txt", ".md", ".yaml", ".yml", ".html", ".xml", ".csv", ".css"})
_TEST_NAME = re.compile(r"(?:^|[._-])(?:test|spec)s?\.[A-Za-z0-9]+$", re.IGNORECASE)  # also a bare test.js


@dataclass(frozen=True, slots=True)
class Changed:
    path: str  # repo-relative
    status: str  # added | modified | removed | renamed | ...


def is_test(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return any(p.casefold() in TEST_DIRS for p in parts[:-1]) or bool(_TEST_NAME.search(parts[-1]))


@dataclass(frozen=True, slots=True)
class FixSplit:
    source: tuple[str, ...]  # project-relative
    tests: tuple[str, ...]  # project-relative
    problems: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Rules:
    """What differs per ecosystem: which files are manifests or locks, which are tests, what the agent may write."""

    is_manifest: Callable[[str], bool]  # by file name
    is_test: Callable[[str], bool]  # by path
    write_refusal: Callable[[str], str | None]


NPM = Rules(MANIFEST_NAMES.__contains__, is_test, write_refusal)


def split_fix(changed: list[Changed], project_dir: str, rules: Rules = NPM) -> FixSplit:
    source: list[str] = []
    tests: list[str] = []
    problems: list[str] = []
    for c in changed:
        name = PurePosixPath(c.path).name
        if c.status not in ("added", "modified", "changed"):
            problems.append(f"fix {c.status} {c.path} (a patch can only write files)")
        elif rules.is_manifest(name):
            problems.append(f"fix edits manifest or lockfile {c.path}")
        elif not inside(c.path, project_dir):
            problems.append(f"fix edits {c.path}, outside the npm project {project_dir or '.'}")
        elif rules.is_test(c.path):
            rel = strip(c.path, project_dir)
            if (why := rules.write_refusal(rel)) is not None and PurePosixPath(
                rel
            ).suffix.lower() not in _DATA_SUFFIXES:
                problems.append(f"fix edits test harness {c.path}: {why}")
            else:
                tests.append(rel)
        else:
            rel = strip(c.path, project_dir)
            if any(p in GENERATED_DIRS for p in PurePosixPath(rel).parts[:-1]):
                problems.append(f"fix edits generated output {c.path}")
            elif (why := rules.write_refusal(rel)) is not None:
                problems.append(f"fix edits {c.path}, which the agent may not write: {why}")
            else:
                source.append(rel)
    if not source and not problems:
        problems.append("fix changes tests only (no source change to repair)")
    return FixSplit(tuple(source), tuple(tests), tuple(problems))
