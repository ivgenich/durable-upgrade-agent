"""One screened pull request, as written to <work dir>/mined/candidates.jsonl (append-only, one JSON per line).

A rerun skips every PR already in the file, so mining is resumable; with the HTTP cache it is also deterministic.
"""

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from ddra.core.paths import work_dir


class Candidate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str  # owner/name#number
    status: Literal["picked", "skipped"]
    reason: str  # why it was skipped, or what made it a pick
    reason_code: str = ""  # set by the yield screens (yield_screens.py) only; "" for every other reason
    stage: Literal["search", "repo", "tree"]  # the screen that decided (tree: on the fetched commits, Python only)
    repo: str
    pr: int
    url: str = ""
    title: str = ""
    bot: str = ""
    merged_at: str = ""
    license: str = ""
    stars: int = 0
    bump_sha: str = ""  # the last bot commit
    fix_sha: str = ""  # the PR's final commit (the human fix)
    parent_sha: str = ""  # parent of the first bot commit
    package: str = ""
    old_version: str = ""
    new_version: str = ""
    lockfile: Literal["npm", "yarn", "uv", "pip", "poetry", "pipenv", "pdm", ""] = ""
    project_dir: str = ""
    node: str = ""  # how the node major was chosen
    image: str = ""
    test_script: str = ""
    fix_source: list[str] = []
    fix_tests: list[str] = []
    label: str = ""  # Python: a preflight finding that would end a live run (missing_integrity)

    @property
    def task_id(self) -> str:
        owner, name = self.repo.split("/", 1)
        return f"mined__{owner}__{name}__{self.pr}"


def default_path() -> Path:
    return work_dir("mined", "candidates.jsonl")


def load(path: Path) -> list[Candidate]:
    if not path.is_file():
        return []
    return [Candidate.model_validate_json(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def append(path: Path, candidate: Candidate) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(candidate.model_dump(), sort_keys=True) + "\n")
