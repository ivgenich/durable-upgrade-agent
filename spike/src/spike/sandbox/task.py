"""Read what a DepBench task needs: base image, repo, commit, test command, patch paths.

Task files are untrusted data: they are parsed here, never executed on the host.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from spike.common.paths import DEPBENCH_TASKS


@dataclass(frozen=True)
class Task:
    name: str
    image: str
    repo_url: str
    base_sha: str
    test_cmd: str
    bump_patch: Path
    fix_patch: Path
    test_patch: Path


def _search(pattern: str, text: str, what: str) -> re.Match[str]:
    match = re.search(pattern, text, re.M | re.S)
    if not match:
        raise ValueError(f"{what} not found")
    return match


def load(name: str) -> Task:
    root = DEPBENCH_TASKS / name
    dockerfile = (root / "environment" / "Dockerfile").read_text()
    verifier = (root / "tests" / "test_state.py").read_text()
    clone = _search(r"git clone (\S+) \. && git checkout (\w+)", dockerfile, "clone line")
    return Task(
        name=name,
        image=_search(r"^FROM\s+(\S+)", dockerfile, "base image").group(1),
        repo_url=clone.group(1),
        base_sha=clone.group(2),
        test_cmd=_search(r"subprocess\.run\(\s*(['\"])(.+?)\1", verifier, "test command").group(2),
        bump_patch=root / "environment" / "patches" / "manifest.patch",
        fix_patch=root / "solution" / "code.patch",
        test_patch=root / "tests" / "test.patch",
    )
