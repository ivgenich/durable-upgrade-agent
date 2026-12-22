"""A local git repository with a uv project: parent, bump and fix commits, and the candidate that names them."""

from pathlib import Path

from ddra.bench.real.mined.record import Candidate
from tests.unit.test_mined_build import commit, git

PYPROJECT = '[project]\nname = "app"\nversion = "1"\nrequires-python = ">=3.12"\ndependencies = ["lib"]\n'


def lock(version: str) -> str:
    return (
        'version = 1\n\n[[package]]\nname = "app"\nversion = "1"\nsource = { virtual = "." }\n'
        'dependencies = [{ name = "lib" }]\n\n'
        f'[[package]]\nname = "lib"\nversion = "{version}"\nsource = {{ registry = "https://pypi.org/simple" }}\n'
        f'wheels = [{{ url = "https://files.pythonhosted.org/packages/lib-{version}-py3-none-any.whl", '
        f'hash = "sha256:{"a" * 64}" }}]\n'
    )


FIX: dict[str, str | None] = {"src/app.py": "new = 1\n", "tests/test_app.py": "def test_x():\n    assert 2\n"}


def make_repo(
    repo: Path,
    *,
    base_extra: dict[str, str] | None = None,
    bump_extra: dict[str, str] | None = None,
    fix: dict[str, str | None] | None = None,
) -> Candidate:
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    base = {"pyproject.toml": PYPROJECT, "uv.lock": lock("1.0"), "src/app.py": "old = 1\n",
            "tests/test_app.py": "def test_x():\n    assert 1\n"}  # fmt: skip
    parent = commit(repo, base | (base_extra or {}), "base")
    bump = commit(repo, {"uv.lock": lock("2.0")} | (bump_extra or {}), "bump")
    fixed = commit(repo, FIX if fix is None else fix, "fix")
    return Candidate(key="o/r#7", status="picked", reason="", stage="repo", repo="o/r", pr=7, license="MIT",
                     parent_sha=parent, bump_sha=bump, fix_sha=fixed, package="Lib", old_version="", new_version="2",
                     lockfile="uv")  # fmt: skip
