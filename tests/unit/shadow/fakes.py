"""Fixtures for the shadow grader tests: a ledger on disk, a fake GitHub reader and a fake sandbox. No network."""

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ddra.bench.real.case import RealCase
from ddra.bench.real.mined.gh import GhError, NotFoundError
from ddra.bench.real.validate import Step, Validation

REPO = "octo/widget"
BASE = "a" * 40
HEAD = "b" * 40
FIX = "c" * 40
HUMAN_FIX = {"src/index.js": "module.exports = 'fixed by a human';\n"}
OUR_PATCH = {"src/index.js": "module.exports = 'fixed by us';\n"}


def case_record(pr: int = 7, head: str = HEAD, ecosystem: str = "npm") -> dict[str, Any]:
    return {
        "kind": "case",
        "case_id": f"{REPO}#{pr}@{head[:12]}",
        "ecosystem": ecosystem,
        "repo": REPO,
        "pr": pr,
        "base_sha": BASE,
        "head_sha": head,
        "package": "left-pad",
        "from_version": "1.0.0",
        "to_version": "2.0.0",
        "failing_checks": ["test"],
        "licence": "MIT",
        "pr_url": f"https://github.com/{REPO}/pull/{pr}",
        "discovered_at": "2026-12-01T00:00:00Z",
    }


def store_patch(root: Path, name: str, patch: dict[str, str]) -> tuple[str, str]:
    """Write a patch file the way a repair would; returns (patch_path, sha256)."""
    rel = f"results/shadow/patches/{name}.json"
    data = json.dumps(patch).encode()
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(data)
    return rel, hashlib.sha256(data).hexdigest()


def repair_record(
    case_id: str, patch_path: str | None, sha: str | None, end_state: str = "PATCH_PROPOSED", cost: float = 0.05
) -> dict[str, Any]:
    return {
        "kind": "repair",
        "case_id": case_id,
        "ran_at": "2026-12-01T01:00:00Z",
        "model": "claude-sonnet-5-5",
        "patch_path": patch_path,
        "patch_sha256": sha,
        "gates": {"visible_tests": "passed"},
        "end_state": end_state,
        "cost_usd": cost,
    }


def write_ledger(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in records), encoding="utf-8")


class FakeGh:
    """GitHub REST answers by path. A missing path is a 404; `fail` makes every read a GhError."""

    def __init__(self, answers: dict[str, Any], *, fail: bool = False) -> None:
        self.answers = answers
        self.fail = fail
        self.paths: list[str] = []

    def rest(self, path: str) -> Any:
        self.paths.append(path)
        if self.fail:
            raise GhError("HTTP 403: rate limit exceeded")
        if path not in self.answers:
            raise NotFoundError(f"HTTP 404 {path}")
        return self.answers[path]


def commit(sha: str, login: str, parents: int = 1) -> dict[str, Any]:
    return {"sha": sha, "author": {"login": login}, "parents": [{"sha": "p"}] * parents}


def merged_with_fix(pr: int = 7) -> dict[str, Any]:
    return {
        f"repos/{REPO}/pulls/{pr}": {"state": "closed", "merged_at": "2026-12-05T00:00:00Z"},
        f"repos/{REPO}/pulls/{pr}/commits?per_page=100": [commit(HEAD, "dependabot[bot]"), commit(FIX, "alice")],
    }


def _step(ok: bool) -> Step:
    return Step(0 if ok else 1, 1.0, tail="upstream test output")


@dataclass
class FakeSandbox:
    """Builds a case folder from fixtures; validate() passes the human fix, and our patch when `ours_pass`."""

    root: Path
    hidden: tuple[str, ...] = ("test/index.test.js",)
    case_valid: bool = True
    ours_pass: bool = True
    built: list[str] = field(default_factory=list)
    validated: list[dict[str, str]] = field(default_factory=list)

    def build(self, case: dict[str, Any], fix_sha: str) -> RealCase:
        self.built.append(fix_sha)
        root = self.root / str(case["pr"])
        (root / "repo" / "src").mkdir(parents=True, exist_ok=True)
        (root / "repo" / "src" / "index.js").write_text("module.exports = 'broken';\n")
        for rel in self.hidden:
            (root / "hidden" / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / "hidden" / rel).write_text("test('x', () => {});\n")
        return RealCase(
            case_id="shadow__x",
            kind="repair",
            expected="patch",
            package=str(case["package"]),
            old_version="1.0.0",
            new_version="2.0.0",
            description="",
            trap="",
            root=root,
            reference=dict(HUMAN_FIX),
            shallow=None,
            image="node:20",
            test_cmd="npm test",
            repo_url=f"https://github.com/{REPO}",
            base_sha=BASE,
            project_dir="",
            license="MIT",
            fix_sha=fix_sha,
        )

    def validate(self, case: RealCase, repeats: int) -> Validation:
        self.validated.append(dict(case.reference))
        out = Validation(case.case_id, case.image, install=_step(True), visible=_step(False), head=_step(False))
        if case.reference == HUMAN_FIX:
            out.fixed = _step(self.case_valid)
            if not self.case_valid:
                out.problems.append("human fix + hidden tests fail (rc 1)")
        else:
            out.fixed = _step(self.ours_pass)
            if not self.ours_pass:
                out.problems.append("human fix + hidden tests fail (rc 1)")
        return out
