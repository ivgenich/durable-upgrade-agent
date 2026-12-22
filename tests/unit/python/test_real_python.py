"""The real Python suite, offline: parsing a DepBench pip task, screening it, and laying out the case. The upstream
fetch is skipped by pre-creating the checkout, so nothing here touches the network or Docker."""

import json
from pathlib import Path

import pytest

from ddra.bench import cases_cli, run_cli
from ddra.bench.python import real
from ddra.bench.python.real_cli import Entry, Manifest
from ddra.bench.real import depbench
from ddra.bench.real.depbench import TaskError
from ddra.bench.real.manifest import Rejected
from ddra.bench.real.mined.screen import ALLOWED_LICENSES
from tests.unit.test_real_cases_build import diff_of, git, write

IMAGE = "python:3.11-bullseye@sha256:" + "0" * 64
SUITE = Path(__file__).resolve().parents[3] / "benchmarks" / "real" / "python"
PYPROJECT = '[project]\nname = "app"\nversion = "1"\nrequires-python = ">=3.11"\ndependencies = ["lib>=1,<2"]\n'
LOCK = 'version = 1\n\n[[package]]\nname = "lib"\nversion = "1.0"\nsource = { registry = "https://pypi.org/simple" }\n'
CMD = "/app/.venv/bin/python -m pytest tests/test_a.py::test_x -x -q"


def task_folder(tmp_path: Path, *, base: dict[str, str], bump: dict[str, str], fix: dict[str, str],
                cmd: str = CMD, cwd: str = "/app") -> tuple[str, Path, Path]:  # fmt: skip
    work = tmp_path / "work"
    repo = work / "o__p__1" / "src"
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    write(repo, base)
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    sha = git(repo, "rev-parse", "HEAD").strip()
    bump_diff = diff_of(repo, bump)
    fix_diff = diff_of(repo, fix)
    test_diff = diff_of(repo, {"tests/test_a.py": "def test_x():\n    assert 2\n"})
    data = tmp_path / "data"
    write(data / "tasks" / "o__p__1", {
        "environment/Dockerfile": f"FROM {IMAGE}\nRUN git clone https://github.com/o/p.git . && git checkout {sha}\n",
        "environment/patches/manifest.patch": bump_diff,
        "solution/code.patch": fix_diff,
        "tests/test.patch": test_diff,
        "tests/test_state.py": (
            f"    result = subprocess.run(\n        '{cmd}',\n        shell=True,\n        cwd=\"{cwd}\",\n"
        ),
    })  # fmt: skip
    rows = [{"folder": "o__p__1", "ecosystem": "pip", "library": "lib", "old_version": "1.0", "new_version": "2.0"}]
    (data / "task_summary.json").write_text(json.dumps(rows))
    return "o__p__1", data, work


BASE = {
    "pyproject.toml": PYPROJECT,
    "uv.lock": LOCK,
    "app.py": "x = 1\n",
    "tests/test_a.py": "def test_x():\n    assert 1\n",
}


def test_a_uv_task_whose_lock_hunk_sits_in_the_fix_is_moved_to_the_bump(tmp_path: Path) -> None:
    bump = {"pyproject.toml": PYPROJECT.replace("<2", "<3")}
    task_id, data, work = task_folder(tmp_path, base=BASE, bump=bump, fix={"uv.lock": LOCK.replace("1.0", "2.0"),
                                                                       "app.py": "x = 2\n"})  # fmt: skip
    task = real.load(task_id, data)
    pt = real.fetch(task, work)
    assert real.screen(task, pt.base) == []
    case = real.build(pt, work)
    assert (case.repo_dir / "uv.lock").read_text() == LOCK.replace("1.0", "2.0")  # head = base + bump + lock hunk
    assert (case.repo_dir / "app.py").read_text() == "x = 1\n"
    assert case.reference == {"app.py": "x = 2\n"}  # the lock is not part of the human fix
    assert case.hidden_files == ("tests/test_a.py",)
    assert case.test_cmd == "python -m pytest tests/test_a.py::test_x -x -q"
    assert (pt.base / "uv.lock").read_text() == LOCK  # the checkout is reset afterwards


@pytest.mark.parametrize(
    ("base", "fix", "cmd", "cwd", "reason"),
    [
        ({**BASE, "poetry.lock": ""}, {"app.py": "x = 2\n"}, CMD, "/app", "lockfile_unsupported"),
        ({"setup.py": "", "app.py": ""}, {"app.py": "x = 2\n"}, CMD, "/app", "no_python_lockfile"),
        (BASE, {"app.py": "x = 2\n", "docs/upgrade.md": "y\n"}, CMD, "/app", "may not write"),
        (BASE, {"app.py": "x = 2\n"}, CMD, "/app/sub", "not at the repository root"),
        (BASE, {"app.py": "x = 2\n"}, "tox -e py311", "/app", "not pytest"),
        ({"README.md": "", "svc/pyproject.toml": PYPROJECT, "svc/uv.lock": LOCK}, {}, CMD, "/app", "subdirectory"),
    ],
)
def test_out_of_scope_tasks_say_why(
    tmp_path: Path, base: dict[str, str], fix: dict[str, str], cmd: str, cwd: str, reason: str
) -> None:
    bump = {"uv.lock": LOCK.replace("1.0", "2.0")} if "uv.lock" in base else {"README.md": "bumped\n"}
    task_id, data, work = task_folder(tmp_path, base=base, bump=bump, fix=fix, cmd=cmd, cwd=cwd)
    task = real.load(task_id, data)
    found = real.screen(task, real.fetch(task, work).base)
    assert found
    assert reason in "; ".join(found)


def test_a_bump_that_changes_no_lock_is_out_of_scope(tmp_path: Path) -> None:
    task_id, data, work = task_folder(tmp_path, base=BASE, bump={"pyproject.toml": PYPROJECT + "\n"}, fix={})
    task = real.load(task_id, data)
    assert "changes no lock" in real.screen(task, real.fetch(task, work).base)[0]


def test_an_npm_task_is_not_a_python_task(tmp_path: Path) -> None:
    task_id, data, _ = task_folder(tmp_path, base=BASE, bump={"uv.lock": LOCK + "\n"}, fix={})
    rows = json.loads((data / "task_summary.json").read_text())
    rows[0]["ecosystem"] = "npm_and_yarn"
    (data / "task_summary.json").write_text(json.dumps(rows))
    depbench._summary.cache_clear()
    with pytest.raises(TaskError, match="not pip"):
        real.load(task_id, data)


def test_the_committed_manifest_parses_and_names_every_task_once() -> None:
    manifest = Manifest.model_validate_json((SUITE / "manifest.json").read_text())
    depbench: list[Entry | Rejected] = [*manifest.cases, *(r for r in manifest.rejected if r.source == "depbench")]
    assert len({r.task_id for r in depbench}) == len(depbench) == 10  # DepBench's 10 pip tasks
    mined = [e.task_id for e in manifest.mined] + [r.task_id for r in manifest.rejected if r.source == "mined"]
    assert len(mined) == len(set(mined))
    assert all(r.reason for r in manifest.rejected)


def test_every_committed_mined_case_is_validated_and_labelled() -> None:
    mined = Manifest.model_validate_json((SUITE / "manifest.json").read_text()).mined
    assert mined
    for e in mined:
        assert e.set is not None
        assert e.python
        assert e.hidden_tests is not None
        assert e.hidden_adds_checks is not None
        assert e.license in ALLOWED_LICENSES


def test_the_python_suites_are_registered() -> None:
    assert {"synthetic/python", "real/python"} <= set(cases_cli.VALIDATORS)
    assert "synthetic/python" in run_cli.SUITES
