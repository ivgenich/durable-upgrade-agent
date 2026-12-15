"""Real suite, offline: parsing DepBench task folders and diffs, and the scope rules. No network, Docker or node."""

import json
from pathlib import Path

import pytest

from ddra.bench.real.case import sandbox_command
from ddra.bench.real.depbench import TaskError, candidate_task_ids, load_task
from ddra.bench.real.diffs import DiffError, Touched, touched
from ddra.bench.real.scope import problems

SHA = "a" * 40
IMAGE = "node:18-bullseye@sha256:" + "0" * 64


def diff(*paths: str, deleted: tuple[str, ...] = ()) -> str:
    blocks = []
    for p in paths:
        mode = "deleted file mode 100644\n" if p in deleted else ""
        blocks.append(f"diff --git a/{p} b/{p}\n{mode}index 1..2 100644\n--- a/{p}\n+++ b/{p}\n@@ -1 +1 @@\n-a\n+b\n")
    return "".join(blocks)


def make_task(
    data: Path,
    task_id: str = "o__r__1",
    *,
    bump: tuple[str, ...] = ("package.json", "package-lock.json"),
    fix: tuple[str, ...] = ("src/a.js",),
    tests: tuple[str, ...] = ("test/a.test.js",),
    cwd: str = "/app",
    cmd: str = "npx jest --ci",
    image: str = IMAGE,
) -> Path:
    root = data / "tasks" / task_id
    for sub in ("environment/patches", "solution", "tests"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    (root / "environment" / "Dockerfile").write_text(
        f"FROM {image}\nWORKDIR /app\nRUN git clone https://github.com/o/r.git . && git checkout {SHA}\n"
    )
    (root / "environment" / "patches" / "manifest.patch").write_text(diff(*bump))
    (root / "solution" / "code.patch").write_text(diff(*fix))
    (root / "tests" / "test.patch").write_text(diff(*tests))
    q = '"' if "'" in cmd else "'"
    (root / "tests" / "test_state.py").write_text(
        f"def test_x():\n    result = subprocess.run(\n        {q}{cmd}{q},\n"
        f'        shell=True,\n        cwd="{cwd}",\n    )\n'
    )
    summary = data / "task_summary.json"
    rows = json.loads(summary.read_text()) if summary.exists() else []
    rows.append(
        {"folder": task_id, "ecosystem": "npm_and_yarn", "library": "lib", "old_version": "1", "new_version": "2"}
    )
    summary.write_text(json.dumps(rows))
    return root


def test_touched_reads_paths_and_deletions() -> None:
    text = diff("a.js", "b/c.ts", deleted=("b/c.ts",))
    assert touched(text) == [Touched("a.js", False), Touched("b/c.ts", True)]


@pytest.mark.parametrize("bad", ["../x.js", "/etc/passwd"])
def test_touched_refuses_unsafe_paths(bad: str) -> None:
    with pytest.raises(DiffError):
        touched(f"diff --git a/{bad} b/{bad}\n")


def test_load_task_reads_image_repo_command_and_folders(tmp_path: Path) -> None:
    make_task(tmp_path, bump=("server/package.json", "server/package-lock.json"), fix=("server/src/a.ts",),
              tests=("server/test/a.spec.ts",), cwd="/app/server/sub", cmd="npx mocha 'src/**/*.spec.js'")  # fmt: skip
    task = load_task("o__r__1", tmp_path)
    assert (task.image, task.repo_url, task.base_sha) == (IMAGE, "https://github.com/o/r", SHA)
    assert task.test_cmd == "npx mocha 'src/**/*.spec.js'"
    assert (task.test_cwd, task.project_dir, task.package_manager) == ("server/sub", "server", "npm")
    assert (task.package, task.old_version, task.new_version) == ("lib", "1", "2")
    assert sandbox_command(task) == "cd sub && npx mocha 'src/**/*.spec.js'"
    assert problems(task) == []


def test_a_yarn_task_is_in_scope_and_runs_where_its_yarn_lock_is(tmp_path: Path) -> None:
    make_task(tmp_path, bump=("functions/package.json", "functions/yarn.lock"), fix=("functions/src/a.ts",),
              tests=("functions/src/a.spec.ts",), cwd="/app/functions")  # fmt: skip
    task = load_task("o__r__1", tmp_path)
    assert (task.package_manager, task.project_dir, task.test_cwd) == ("yarn", "functions", "functions")
    assert problems(task) == []
    assert candidate_task_ids(tmp_path) == ["o__r__1"]


def test_load_task_refuses_an_unpinned_image(tmp_path: Path) -> None:
    make_task(tmp_path, image="node:18-bullseye")
    with pytest.raises(TaskError, match="pinned node image"):
        load_task("o__r__1", tmp_path)


def test_load_task_refuses_odd_ids_and_missing_tasks(tmp_path: Path) -> None:
    make_task(tmp_path)
    with pytest.raises(TaskError):
        load_task("../o__r__1", tmp_path)
    with pytest.raises(TaskError, match="not found"):
        load_task("o__r__2", tmp_path)


def test_command_runs_in_the_project_root_by_default(tmp_path: Path) -> None:
    make_task(tmp_path)
    assert sandbox_command(load_task("o__r__1", tmp_path)) == "npx jest --ci"


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"bump": ("package.json", "pnpm-lock.yaml")}, "package manager is pnpm"),
        ({"bump": ("package.json", "yarn.lock", "package-lock.json")}, "package manager is mixed"),
        ({"bump": ("package.json",)}, "package manager is none"),
        ({"fix": ("src/a.js", "package.json")}, "human fix edits manifests"),
        ({"fix": ("src/a.vue",)}, "may not write: ['src/a.vue']"),
        ({"fix": ("README.md",)}, "may not write"),
        ({"fix": (".eslintrc.js",)}, "may not write"),
        ({"bump": ("server/package-lock.json",), "fix": ("client/a.js",)}, "outside the npm project server"),
        ({"bump": ("server/package-lock.json",), "fix": ("server/a.js",), "tests": ()}, "tests run in"),
    ],
)
def test_scope_names_why_a_task_is_out(tmp_path: Path, kwargs: dict[str, tuple[str, ...]], reason: str) -> None:
    make_task(tmp_path, **kwargs)  # type: ignore[arg-type]
    found = problems(load_task("o__r__1", tmp_path))
    assert any(reason in p for p in found), found


def test_scope_refuses_hidden_tests_that_delete(tmp_path: Path) -> None:
    make_task(tmp_path)
    assert problems(load_task("o__r__1", tmp_path), deleted_tests=("test/old.js",))
