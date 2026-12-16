"""Real suite, offline: building a case from a local git repo, the graded tree, the manifest, suite dispatch.

The upstream fetch is skipped by pre-creating the checkout (build reuses a checkout that has the pinned commit),
so nothing here touches the network or Docker.
"""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from ddra.bench import cases_cli, run_cli
from ddra.bench.cases import list_cases
from ddra.bench.real.build import OutOfScopeError, build
from ddra.bench.real.depbench import dataset_dir, load_task
from ddra.bench.real.grading import graded_tree
from ddra.bench.real.manifest import Entry, load_manifest
from ddra.bench.real.scope import problems
from ddra.bench.real.suite import check_entry
from ddra.core.images import NODE_IMAGE
from ddra.core.path_policy import PolicyError

SUITE = Path(__file__).resolve().parents[2] / "benchmarks" / "real"
IMAGE = "node:18-bullseye@sha256:" + "0" * 64


def git(cwd: Path, *args: str) -> str:
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin:/usr/local/bin"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def diff_of(repo: Path, files: dict[str, str]) -> str:
    """The `git diff` that turns HEAD into HEAD + files (then reverts the work tree)."""
    write(repo, files)
    git(repo, "add", "-A")
    out = git(repo, "diff", "--cached")
    git(repo, "reset", "-q", "--hard")
    return out


def make_task(tmp_path: Path, lock: str = "package-lock.json", base_lock: str = "{}\n",
              head_lock: str = '{"l": 2}\n') -> tuple[str, Path, Path]:  # fmt: skip
    """A DepBench-shaped task over a local repo whose project lives in `app/`; returns (task_id, dataset, work)."""
    work = tmp_path / "work"
    repo = work / "o__r__1" / "src"
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    write(repo, {"app/package.json": '{"v": 1}\n', f"app/{lock}": base_lock, "app/src/a.js": "old\n",
                 "app/test/a.test.js": "t1\n", "README.md": "r\n"})  # fmt: skip
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    sha = git(repo, "rev-parse", "HEAD").strip()
    bump = diff_of(repo, {"app/package.json": '{"v": 2}\n', f"app/{lock}": head_lock})
    fix = diff_of(repo, {"app/src/a.js": "new\n"})
    test = diff_of(repo, {"app/test/a.test.js": "t2\n", "app/test/fixture.yaml": "y\n"})
    data = tmp_path / "data"
    root = data / "tasks" / "o__r__1"
    write(root, {
        "environment/Dockerfile": f"FROM {IMAGE}\nRUN git clone https://github.com/o/r.git . && git checkout {sha}\n",
        "environment/patches/manifest.patch": bump,
        "solution/code.patch": fix,
        "tests/test.patch": test,
        "tests/test_state.py": "    result = subprocess.run(\n        'npx jest',\n        shell=True,\n"
        '        cwd="/app/app/test",\n',
    })  # fmt: skip
    summary = [
        {"folder": "o__r__1", "ecosystem": "npm_and_yarn", "library": "x", "old_version": "1", "new_version": "2"}
    ]
    (data / "task_summary.json").write_text(json.dumps(summary))
    return "o__r__1", data, work


@pytest.fixture
def task_and_root(tmp_path: Path) -> tuple[str, Path, Path]:
    return make_task(tmp_path)


YARN_V1 = "# yarn lockfile v1\n\n\n"


def test_build_takes_a_yarn_v1_task(tmp_path: Path) -> None:
    task_id, data, work = make_task(tmp_path, "yarn.lock", YARN_V1, YARN_V1 + 'a@^1:\n  version "1.0.0"\n')
    case = build(load_task(task_id, data), root=work)
    assert (case.repo_dir / "yarn.lock").read_text().startswith(YARN_V1)
    assert case.project_dir == "app"


@pytest.mark.parametrize(
    ("lock", "head"),
    [("yarn.lock", "__metadata:\n  version: 6\n"), ("yarn.lock", 'a@^1:\n  version "1.0.0"\n')],
)
def test_build_refuses_a_yarn_lock_that_is_not_v1(tmp_path: Path, lock: str, head: str) -> None:
    task_id, data, work = make_task(tmp_path, lock, YARN_V1, head)
    with pytest.raises(OutOfScopeError, match="lockfile unsupported"):
        build(load_task(task_id, data), root=work)


def test_manifest_drift_names_the_package_manager(tmp_path: Path) -> None:
    task_id, data, _ = make_task(tmp_path, "yarn.lock", YARN_V1, YARN_V1 + 'a@^1:\n  version "1.0.0"\n')
    task = load_task(task_id, data)
    entry = Entry(task_id=task_id, package="x", old_version="1", new_version="2", image=IMAGE, project_dir="app",
                  license="MIT", set="trigger")  # fmt: skip
    assert check_entry(entry, task) == ["package_manager: manifest 'npm', dataset 'yarn'"]
    assert check_entry(entry.model_copy(update={"package_manager": "yarn"}), task) == []


def test_build_lays_out_head_hidden_and_reference(task_and_root: tuple[str, Path, Path]) -> None:
    task_id, data, work = task_and_root
    case = build(load_task(task_id, data), license_id="MIT", root=work)
    assert (case.repo_dir / "package.json").read_text() == '{"v": 2}\n'  # head = base + bump, project folder only
    assert not (case.repo_dir / "README.md").exists()
    assert (case.repo_dir / "test" / "a.test.js").read_text() == "t1\n"  # hidden tests are not in head
    assert case.hidden_files == ("test/a.test.js", "test/fixture.yaml")
    assert (case.hidden_dir / "test" / "a.test.js").read_text() == "t2\n"
    assert case.reference == {"src/a.js": "new\n"}
    fix = (data / "tasks" / task_id / "solution" / "code.patch").read_bytes()
    assert case.fix_patch_sha256 == hashlib.sha256(fix).hexdigest()  # what run records name the human fix by
    assert (case.test_cmd, case.image, case.license, case.project_dir) == ("cd test && npx jest", IMAGE, "MIT", "app")
    assert (work / task_id / "src" / "app" / "src" / "a.js").read_text() == "old\n"  # checkout reset afterwards
    again = build(load_task(task_id, data), license_id="MIT", root=work)  # stamp matches: reused
    assert again.reference == case.reference


def test_build_refuses_an_out_of_scope_task(task_and_root: tuple[str, Path, Path]) -> None:
    task_id, data, work = task_and_root
    fix = data / "tasks" / task_id / "solution" / "code.patch"
    fix.write_text(fix.read_text().replace("app/src/a.js", "app/src/a.vue"))
    with pytest.raises(OutOfScopeError, match="may not write"):
        build(load_task(task_id, data), root=work)


def test_graded_tree_puts_hidden_files_over_edits(task_and_root: tuple[str, Path, Path], tmp_path: Path) -> None:
    task_id, data, work = task_and_root
    case = build(load_task(task_id, data), root=work)
    graded = graded_tree(case, {"src/a.js": b"agent\n", "test/a.test.js": b"agent edit\n"}, tmp_path / "g")
    assert graded.read("src/a.js").content == b"agent\n"
    assert graded.read("test/a.test.js").content == b"t2\n"
    assert graded.read("test/fixture.yaml").content == b"y\n"  # hidden fixtures of any type reach the tree
    with pytest.raises(PolicyError):
        graded_tree(case, {"package.json": b"{}"}, tmp_path / "g2")


def test_committed_manifest_shape() -> None:
    manifest = load_manifest(SUITE)
    assert manifest.cases
    assert len(manifest.cases) <= 40
    assert all(e.license and e.license != "unknown" for e in manifest.cases)
    ids = [e.task_id for e in manifest.cases] + [r.task_id for r in (*manifest.rejected, *manifest.pending)]
    assert len(ids) == len(set(ids))
    assert all(r.reason for r in (*manifest.rejected, *manifest.pending))


@pytest.mark.skipif(not (dataset_dir() / "task_summary.json").is_file(), reason="DepBench dataset not downloaded")
def test_manifest_matches_the_dataset_and_is_in_scope() -> None:
    for entry in load_manifest(SUITE).cases:
        if entry.source == "mined":  # mined cases have no DepBench task; test_mined_build covers them
            continue
        task = load_task(entry.task_id)
        assert check_entry(entry, task) == [], entry.task_id
        assert problems(task) == [], entry.task_id


def test_suites_dispatch_by_name() -> None:
    assert (
        set(run_cli.SUITES)
        == set(cases_cli.VALIDATORS)
        == {
            "synthetic",
            "real",
            "synthetic/python",
            "real/python",
            "holdout",
            "holdout-2",
        }
    )
    synthetic = list_cases(SUITE.parent / "synthetic")[0]  # synthetic cases keep the default image
    assert run_cli.case_options(synthetic) == {"image": NODE_IMAGE}


def test_build_applies_a_patch_that_lacks_its_last_newline(task_and_root: tuple[str, Path, Path]) -> None:
    task_id, data, work = task_and_root  # several DepBench yarn bumps end without "\n"; git calls that corrupt
    bump = data / "tasks" / task_id / "environment" / "patches" / "manifest.patch"
    bump.write_bytes(bump.read_bytes().rstrip(b"\n"))
    before = bump.read_bytes()
    case = build(load_task(task_id, data), root=work)
    assert (case.repo_dir / "package-lock.json").read_text() == '{"l": 2}\n'
    assert bump.read_bytes() == before  # the dataset file is left as it is
