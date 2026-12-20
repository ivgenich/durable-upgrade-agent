"""The fake GitHub as its own process (tests/fakes/serve.py), seeded with the burst's PRs, and read back after."""

import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from scripts.load.script import TITLE, case_files

ROOT = Path(__file__).parents[2]


@dataclass(frozen=True)
class SeededPR:
    repo: str
    number: int
    head_ref: str
    head_sha: str
    base_ref: str
    base_sha: str
    author: str

    @property
    def key(self) -> str:
        return f"{self.repo}#{self.number}"


def start(port: int, log: Path) -> subprocess.Popen[bytes]:
    out = log.open("ab")
    proc = subprocess.Popen(
        [sys.executable, "-m", "tests.fakes.serve", "--port", str(port)], cwd=ROOT, stdout=out, stderr=out
    )
    url = f"http://127.0.0.1:{port}"
    for _ in range(200):
        try:
            httpx.get(f"{url}/_fake/journal", timeout=0.5)
            return proc
        except httpx.TransportError:
            time.sleep(0.05)
    proc.kill()
    raise RuntimeError("the fake GitHub did not start")


def repo_names(owner: str, repos: int) -> list[str]:
    return [f"{owner}/svc-{i:02d}" for i in range(repos)]


def create_repos(url: str, names: list[str]) -> None:
    """Each repo with its base branch only, before the service starts: its start-up catch-up lists them (no PRs)."""
    base, _head = case_files()
    with httpx.Client(base_url=url, timeout=30) as http:
        for name in names:
            http.post("/_fake/repo", json={"repo": name, "files": base}).raise_for_status()


def seed(url: str, owner: str, repos: int, prs: int) -> list[SeededPR]:
    """`prs` PRs spread round-robin over `repos` repos, numbered from 1 in each repo."""
    base, head = case_files()
    names = repo_names(owner, repos)
    seeded: list[SeededPR] = []
    with httpx.Client(base_url=url, timeout=30) as http:
        for i in range(prs):
            repo, number = names[i % repos], i // repos + 1
            body = {
                "repo": repo,
                "number": number,
                "branch": f"dependabot/npm_and_yarn/fmt-2.0.0-pr{number}",
                "base_files": base,
                "head_files": head,
                "title": TITLE,
            }
            r = http.post("/_fake/seed", json=body)
            r.raise_for_status()
            d = r.json()
            seeded.append(
                SeededPR(repo, number, d["head_ref"], d["head_sha"], d["base_ref"], d["base_sha"], d["author"])
            )
    return seeded


def journal(url: str) -> dict[str, Any]:
    r = httpx.get(f"{url}/_fake/journal", timeout=60)
    r.raise_for_status()
    data: dict[str, Any] = r.json()
    return data


def pull(url: str, pr: SeededPR) -> dict[str, Any]:
    r = httpx.get(f"{url}/_fake/pull", params={"repo": pr.repo, "number": pr.number}, timeout=30)
    r.raise_for_status()
    data: dict[str, Any] = r.json()
    return data
