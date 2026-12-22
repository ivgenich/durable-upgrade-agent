"""A mined Python case in benchmarks/real/python/manifest.json: a public PR, three commits and what we expect of it."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ddra.bench.real.manifest import CaseSet
from ddra.bench.real.mined.record import Candidate

_SHA = r"^[0-9a-f]{40}$"


class MinedEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    task_id: str = Field(pattern=r"^minedpy__[A-Za-z0-9_.-]+$")
    package: str
    old_version: str
    new_version: str
    lock: Literal["uv", "pip"]
    python: str = Field(default="", pattern=r"^(3\.1[1234])?$")  # "": not validated yet
    license: str  # SPDX id, as GitHub reports it
    repo_url: str = Field(pattern=r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
    pr: int = Field(gt=0)
    parent_sha: str = Field(pattern=_SHA)
    bump_sha: str = Field(pattern=_SHA)
    fix_sha: str = Field(pattern=_SHA)
    set: CaseSet | None = None  # None: not validated yet
    hidden_tests: bool | None = None  # False: graded by the visible tests only, so a wrong patch cannot be seen
    live_preflight: str = ""  # a finding that ends a live run before the model (missing_integrity: pins, no hashes)
    # Read by hand: False when the human's test change adds no check, so the hidden tests see no more than the visible.
    hidden_adds_checks: bool | None = None
    platform: Literal["", "linux/amd64"] = ""  # set when a locked package has a Linux wheel for x86_64 only
    note: str = ""


def task_id(c: Candidate) -> str:
    return c.task_id.replace("mined__", "minedpy__", 1)


def entry_from(c: Candidate) -> MinedEntry:
    if c.status != "picked" or c.lockfile not in ("uv", "pip"):
        raise ValueError(f"{c.key} is not a Python pick: {c.reason}")
    return MinedEntry(
        task_id=task_id(c),
        package=c.package,
        old_version=c.old_version,
        new_version=c.new_version,
        lock="uv" if c.lockfile == "uv" else "pip",
        license=c.license,
        repo_url=f"https://github.com/{c.repo}",
        pr=c.pr,
        parent_sha=c.parent_sha,
        bump_sha=c.bump_sha,
        fix_sha=c.fix_sha,
        live_preflight=c.label,
    )
