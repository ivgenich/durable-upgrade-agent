"""benchmarks/real/manifest.json: which DepBench tasks form the real suite, and what we expect of each.

Only task IDs and small expected properties live in the repository. Everything else is read from the DepBench
dataset and the pinned upstream commit at build time, and the expected properties are checked against it.
"""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MANIFEST = "manifest.json"
CaseSet = Literal["trigger", "silent_break"]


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


class Rejected(BaseModel):
    """A candidate that is not a case: out of scope, failed validation, or (in `pending`) not validated yet."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    task_id: str
    reason: str


class Source(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    dataset: str
    archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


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
    return manifest
