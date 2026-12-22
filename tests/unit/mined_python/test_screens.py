"""The Python miner's pure rules: file kinds, titles, CI job names, the bump's own diff."""

import pytest

from ddra.bench.real.mined.files import Changed, split_fix
from ddra.bench.real.mined.python import files, jobs, titles
from ddra.bench.real.mined.python.screen import bump_kind


@pytest.mark.parametrize(
    ("path", "kind"),
    [("uv.lock", "uv"), ("requirements-dev.txt", "pip"), ("poetry.lock", "poetry"), ("Pipfile.lock", "pipenv"),
     ("sub/pdm.lock", "pdm"), ("pyproject.toml", ""), ("requirements.in", ""), ("src/app.py", "")],
)  # fmt: skip
def test_lock_kind(path: str, kind: str) -> None:
    assert files.lock_kind(path) == kind


def test_tests_and_sources() -> None:
    assert all(files.is_test(p) for p in ("tests/data.json", "pkg/test_a.py", "a_test.py", "pkg/tests.py"))
    assert not any(files.is_test(p) for p in ("src/contest.py", "src/testing_tools.py", "latest.py"))
    assert files.is_source("src/app.py")
    assert not any(files.is_source(p) for p in ("tests/test_a.py", "setup.py", "conftest.py", "docs/conf.py", "a.md"))


@pytest.mark.parametrize(
    ("path", "status", "code"),
    [("tests/test_a.py", "modified", "fix_tests_only"), ("CHANGELOG.md", "modified", "fix_tests_only"),
     ("pyproject.toml", "modified", "fix_edits_manifest"), ("tests/conftest.py", "modified", "fix_edits_harness"),
     ("src/a.py", "removed", "fix_deletes_or_renames"), (".github/workflows/ci.yml", "modified",
                                                         "fix_edits_refused_file")],
)  # fmt: skip
def test_why_a_fix_is_out(path: str, status: str, code: str) -> None:
    changed = [Changed(path, status), *([Changed("src/b.py", "modified")] if code != "fix_tests_only" else [])]
    if path == "CHANGELOG.md":
        changed.append(Changed("tests/test_a.py", "modified"))
        code = "fix_edits_refused_file"
    assert files.fix_code(changed, split_fix(changed, "", files.RULES).problems) == code


def test_a_fix_that_only_adds_docs_is_a_near_miss_with_its_own_code() -> None:
    changed = [Changed("src/a.py", "modified"), Changed("docs/index.rst", "modified")]
    assert files.fix_code(changed, split_fix(changed, "", files.RULES).problems) == "fix_also_edits_docs"


def test_titles() -> None:
    bump = titles.parse("build(deps): bump uvicorn[standard] from 0.30.1 to 0.35.0")
    assert bump is not None
    assert (bump.package, bump.old_version, bump.new_version) == ("uvicorn", "0.30.1", "0.35.0")
    bump = titles.parse("chore(deps): update dependency pydantic to v2.12.0")
    assert bump is not None
    assert (bump.package, bump.old_version, bump.new_version) == ("pydantic", "", "2.12.0")
    assert titles.parse("Bump the dev group with 3 updates") is None
    assert titles.parse("Update pydantic requirement from <2 to <3") is None


@pytest.mark.parametrize(
    ("name", "verdict"),
    [("pytest (3.12)", True), ("Python 3.11", True), ("tox / mypy tests", True), ("mypy", False), ("pre-commit", False),
     ("docs build", False), ("lint / python", False), ("build", None)],
)  # fmt: skip
def test_job_names(name: str, verdict: bool | None) -> None:
    assert jobs.is_test_job(name) is verdict


def test_the_bumps_own_diff() -> None:
    assert bump_kind(["pyproject.toml", "uv.lock"]) == ("uv", "")
    assert bump_kind(["requirements.txt", "poetry.lock"]) == ("poetry", "")
    assert "at the root" in bump_kind(["api/requirements.txt"])[1]
    assert "more than manifests" in bump_kind(["uv.lock", "src/app.py"])[1]
