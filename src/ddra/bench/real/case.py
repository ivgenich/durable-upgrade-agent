"""RealCase: a synthetic-shaped Case built from a DepBench task, plus the image and command it runs with."""

import shlex
from dataclasses import dataclass

from ddra.bench.case_load import Case
from ddra.bench.real.depbench import DepbenchTask
from ddra.bench.real.grading import hidden_paths
from ddra.bench.real.scope import strip


@dataclass(frozen=True, slots=True)
class RealCase(Case):
    image: str  # the task's pinned node image (name@sha256)
    test_cmd: str  # run in /sandbox/repo (the npm project), e.g. `cd packages/core && npx mocha ...`
    repo_url: str
    base_sha: str
    project_dir: str
    license: str
    fix_sha: str = ""  # mined cases: the commit the human fix comes from (DepBench pins only the base)

    @property
    def origin(self) -> dict[str, str]:
        """Where the human fix's files come from: repo, commit and licence (for fingerprint-only records)."""
        return {"repo": self.repo_url, "commit": self.fix_sha or self.base_sha, "license": self.license}

    @property
    def hidden_files(self) -> tuple[str, ...]:
        """Every hidden file (tests and fixtures, any type), repo-relative."""
        return tuple(sorted(hidden_paths(self)))


def sandbox_command(task: DepbenchTask) -> str:
    """DepBench's command, prefixed with `cd <folder>` when it runs below the npm project root."""
    rel = strip(task.test_cwd, task.project_dir) if task.test_cwd != task.project_dir else ""
    return f"cd {shlex.quote(rel)} && {task.test_cmd}" if rel else task.test_cmd
