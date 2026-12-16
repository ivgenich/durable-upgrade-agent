"""benchmarks/real/manifest.json: which DepBench tasks and mined PRs form the real suite, and what we expect of each.

Only task IDs, commit SHAs and small expected properties live in the repository. A DepBench case is read from the
DepBench dataset and the pinned upstream commit at build time, and the expected properties are checked against it.
A mined case (`source: "mined"`) names a public repo, the bot PR and three commits: the bump's parent, the bot's
bump and the human fix; it is fetched from GitHub at build time.
"""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MANIFEST = "manifest.json"
CaseSet = Literal["trigger", "silent_break"]
CaseSource = Literal["depbench", "mined"]
_SHA = r"^([0-9a-f]{40})?$"


class Entry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    task_id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    package: str
    old_version: str
    new_version: str
    image: str = Field(pattern=r"^node:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}$")
    project_dir: str = ""  # where the npm or yarn lockfile lives ("" = repo root)
    package_manager: Literal["npm", "yarn"] = "npm"  # which lockfile the bump changes (yarn: v1)
    license: str  # SPDX id of the upstream repository, as GitHub reports it
    # trigger: the repo's own tests fail on the bump (a real bot PR would be red). silent_break: they stay green,
    # only DepBench's hidden tests catch it, so the service would never start on such a PR.
    set: CaseSet
    note: str = ""
    # True: the human fix changed test files, kept as the hidden tests. False: it changed none, so grading re-runs
    # the visible tests and a wrong patch that passes them cannot be seen (bench.graded). None: not recorded yet (a
    # mined candidate). Building the case checks it (suite.load_entry).
    hidden_tests: bool | None = None
    source: CaseSource = "depbench"
    # Mined cases only: where the case comes from (a merged Dependabot or Renovate PR) and the command its tests run.
    repo_url: str = Field(default="", pattern=r"^(https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?$")
    pr: int = 0
    parent_sha: str = Field(default="", pattern=_SHA)
    bump_sha: str = Field(default="", pattern=_SHA)
    fix_sha: str = Field(default="", pattern=_SHA)
    test_cmd: str = ""

    @model_validator(mode="after")
    def _mined_fields(self) -> Entry:
        mined = (self.repo_url, self.pr, self.parent_sha, self.bump_sha, self.fix_sha, self.test_cmd)
        if self.source == "mined" and not all(mined):
            raise ValueError(f"{self.task_id}: a mined case needs repo_url, pr, parent/bump/fix shas and test_cmd")
        if self.source == "depbench" and any(mined):
            raise ValueError(f"{self.task_id}: mined-only fields on a DepBench case")
        return self


class Rejected(BaseModel):
    """A candidate that is not a case: out of scope, failed validation, or (in `pending`) not validated yet."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    task_id: str
    reason: str
    source: CaseSource = "depbench"


class Source(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    dataset: str
    # Checked by `ddra-bench cases fetch` (depbench_source). Empty only in a suite with no DepBench case (holdout).
    archive_sha256: str = Field(default="", pattern=r"^([0-9a-f]{64})?$")
    url: str = ""  # the archive, at a pinned dataset revision
    revision: str = ""
    citation: str = ""
    licence_note: str = ""
    mined: str = ""  # how the mined cases were found (ddra-bench cases mine)


class Manifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["1"]
    source: Source
    cases: list[Entry]
    rejected: list[Rejected] = []
    pending: list[Rejected] = []  # in scope, but validation could not run yet (reason says what blocked it)


def load_manifest(suite_dir: Path) -> Manifest:
    manifest = Manifest.model_validate_json((suite_dir / MANIFEST).read_text(encoding="utf-8"))
    ids = [e.task_id for e in manifest.cases]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{suite_dir / MANIFEST}: duplicate task ids")
    if not manifest.source.archive_sha256 and any(e.source == "depbench" for e in manifest.cases):
        raise ValueError(f"{suite_dir / MANIFEST}: DepBench cases need source.archive_sha256")
    return manifest
