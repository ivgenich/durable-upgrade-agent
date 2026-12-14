"""Mined cases, offline: building a case from a local git repo (parent, bump, fix commits), the manifest entry,
validate_cli's lookup of picks, the flaky-check verdict and digest-only records. No network or Docker."""

import base64
import hashlib
import subprocess
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from ddra.bench.real import validate_cli
from ddra.bench.real.build import OutOfScopeError
from ddra.bench.real.manifest import Entry, load_manifest
from ddra.bench.real.mined import record
from ddra.bench.real.mined.build import build_mined
from ddra.bench.real.mined.entry import entry_from
from ddra.bench.real.suite import load_entry
from ddra.bench.real.validate import Step, flaky
from ddra.bench.records import Outcome, RunRecord, with_patch_digests

IMAGE = "node:18-bullseye@sha256:" + "0" * 64
SUITE = Path(__file__).resolve().parents[2] / "benchmarks" / "real"


def git(cwd: Path, *args: str) -> str:
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin:/usr/local/bin"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


def commit(repo: Path, files: Mapping[str, str | None], msg: str) -> str:
    for rel, text in files.items():
        if text is None:
            (repo / rel).unlink()
            continue
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg)
    return git(repo, "rev-parse", "HEAD").strip()


Files = Mapping[str, str | None]


def make_repo(root: Path, task_id: str, fix: Files, bump_extra: Files | None = None,
              lock: str = "package-lock.json") -> Entry:  # fmt: skip
    repo = root / task_id / "src"
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    base_lock = "{}\n" if lock != "yarn.lock" else "# yarn lockfile v1\n"
    parent = commit(repo, {"package.json": '{"v": 1}\n', lock: base_lock, "src/a.js": "old\n",
                           "test/a.test.js": "t1\n", "README.md": "r\n"}, "base")  # fmt: skip
    bump = commit(repo, {"package.json": '{"v": 2}\n', lock: '{"l": 2}\n' if lock != "yarn.lock"
                         else "# yarn lockfile v1\n\na@^2:\n", **(bump_extra or {})}, "bump")  # fmt: skip
    fixed = commit(repo, fix, "fix")
    return Entry(task_id=task_id, source="mined", package="x", old_version="1", new_version="2", image=IMAGE,
                 package_manager="yarn" if lock == "yarn.lock" else "npm", license="MIT", set="trigger",
                 repo_url="https://github.com/o/r", pr=7, parent_sha=parent, bump_sha=bump, fix_sha=fixed,
                 test_cmd="npm test")  # fmt: skip


FIX = {"src/a.js": "new\n", "test/a.test.js": "t2\n", "test/__snapshots__/a.snap": "s\n"}


def test_build_mined_lays_out_head_hidden_and_reference(tmp_path: Path) -> None:
    entry = make_repo(tmp_path, "mined__o__r__7", FIX)
    case = load_entry(entry, root=tmp_path)  # suite dispatch: source "mined"
    assert (case.repo_dir / "package.json").read_text() == '{"v": 2}\n'  # head = the bot's bump commit
    assert (case.repo_dir / "src" / "a.js").read_text() == "old\n"
    assert (case.repo_dir / "test" / "a.test.js").read_text() == "t1\n"
    assert case.hidden_files == ("test/__snapshots__/a.snap", "test/a.test.js")
    assert (case.hidden_dir / "test" / "a.test.js").read_text() == "t2\n"
    assert case.reference == {"src/a.js": "new\n"}
    assert (case.test_cmd, case.image, case.base_sha) == ("npm test", IMAGE, entry.parent_sha)
    assert case.origin == {"repo": "https://github.com/o/r", "commit": entry.fix_sha, "license": "MIT"}
    assert build_mined(entry, root=tmp_path).reference == case.reference  # stamp matches: reused


def test_build_mined_takes_a_workspace_bump(tmp_path: Path) -> None:
    case = build_mined(make_repo(tmp_path, "w", FIX, {"packages/core/package.json": '{"d": 2}\n'}), root=tmp_path)
    assert case.reference == {"src/a.js": "new\n"}


def test_build_mined_takes_yarn_v1(tmp_path: Path) -> None:
    case = build_mined(make_repo(tmp_path, "y", FIX, lock="yarn.lock"), root=tmp_path)
    assert (case.repo_dir / "yarn.lock").read_text().startswith("# yarn lockfile v1")


@pytest.mark.parametrize(
    ("fix", "bump_extra", "match"),
    [
        ({"src/a.js": "new\n", "package.json": '{"v": 3}\n'}, None, "manifest or lockfile"),
        ({"src/a.js": None}, None, "a patch can only write files"),
        ({"test/a.test.js": "t2\n"}, None, "tests only"),
        ({"src/a.vue": "v\n"}, None, "may not write"),
        (FIX, {".github/workflows/ci.yml": "x\n"}, "besides package.json files and the lockfile"),
    ],
)
def test_build_mined_refuses_out_of_scope(tmp_path: Path, fix: Mapping[str, str | None],
                                          bump_extra: Mapping[str, str | None] | None, match: str) -> None:  # fmt: skip
    entry = make_repo(tmp_path, "m", fix, bump_extra)
    with pytest.raises(OutOfScopeError, match=match):
        build_mined(entry, root=tmp_path)
    assert not (tmp_path / "m" / "case").exists()


def test_build_mined_checks_the_lockfile_kind(tmp_path: Path) -> None:
    entry = make_repo(tmp_path, "k", FIX)
    with pytest.raises(OutOfScopeError, match=r"bump does not change yarn\.lock"):
        build_mined(entry.model_copy(update={"package_manager": "yarn"}), root=tmp_path)


def test_mined_entry_needs_its_fields() -> None:
    with pytest.raises(ValidationError, match="a mined case needs"):
        Entry(task_id="m", source="mined", package="x", old_version="1", new_version="2", image=IMAGE,
              license="MIT", set="trigger")  # fmt: skip
    with pytest.raises(ValidationError, match="mined-only fields"):
        Entry(task_id="d", package="x", old_version="1", new_version="2", image=IMAGE, license="MIT",
              set="trigger", pr=3)  # fmt: skip


def test_committed_manifest_still_loads_and_counts_by_source() -> None:
    manifest = load_manifest(SUITE)
    assert all(e.source == "depbench" for e in manifest.cases if not e.task_id.startswith("mined__"))
    assert all(e.source == "mined" and e.repo_url for e in manifest.cases if e.task_id.startswith("mined__"))


def test_validate_cli_resolves_a_mined_pick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry = make_repo(tmp_path, "mined__o__r__7", FIX)
    cands = tmp_path / "candidates.jsonl"
    record.append(cands, record.Candidate(key="o/r#7", status="picked", reason="", stage="repo", repo="o/r", pr=7,
                                          bump_sha=entry.bump_sha, fix_sha=entry.fix_sha, parent_sha=entry.parent_sha,
                                          package="x", old_version="1", new_version="2", lockfile="npm",
                                          license="MIT", image=IMAGE))  # fmt: skip
    assert entry_from(record.load(cands)[0]) == entry.model_copy(update={"note": ""})
    monkeypatch.setattr("ddra.bench.real.suite.build_mined", lambda e, root=None: build_mined(e, root=tmp_path))
    case = validate_cli.resolve("mined__o__r__7", {}, cands)
    assert case.reference == {"src/a.js": "new\n"}
    with pytest.raises(ValueError, match="not a picked candidate"):
        validate_cli.resolve("mined__o__r__8", {}, cands)


def step(rc: int) -> Step:
    return Step(rc, 1.0)


def test_flaky_flags_a_changed_verdict_only() -> None:
    first = {"visible": step(1), "head": step(1), "fixed": step(0)}
    assert flaky(first, [{"visible": step(2), "head": step(1), "fixed": step(0)}]) == []  # rc differs, verdict same
    assert flaky(first, [{"visible": step(1), "head": step(1), "fixed": step(1)}]) == [
        "flaky: fixed passed on run 1, not on run 2"
    ]
    assert flaky(first, []) == []


def test_with_patch_digests_keeps_paths_and_drops_content() -> None:
    rec = RunRecord(schema_version="1", run_id="r", case_id="c", suite="real", provider="mock", model="reference",
                    effort="medium", pricing_version="none", started_at=datetime(2026, 12, 14, tzinfo=UTC),
                    outcome=Outcome.NEEDS_HUMAN, reason_codes=[], gates_passed=False, hidden_tests_pass=True,
                    visible_before_rc=1, visible_after_rc=1, llm_calls=0, tool_calls=0, input_tokens=0,
                    output_tokens=0, cache_read_tokens=0, cache_write_tokens=0, usd=0.0, edited_files=["src/a.js"],
                    patch_b64={"src/a.js": base64.b64encode(b"new\n").decode()})  # fmt: skip
    origin = {"repo": "https://github.com/o/r", "commit": "f" * 40, "license": "MIT"}
    out = with_patch_digests(rec, origin)
    assert out.patch_b64 is None
    assert out.patch_origin == origin
    assert out.patch_sha256 == {"src/a.js": hashlib.sha256(b"new\n").hexdigest()}
    assert out.model_dump(exclude={"patch_b64", "patch_sha256", "patch_origin"}) == rec.model_dump(
        exclude={"patch_b64", "patch_sha256", "patch_origin"}
    )


@pytest.mark.parametrize(
    ("codes", "problems", "reruns"),
    [
        ([1, 1, 0, 1, 1, 0], [], [{"visible": 1, "head": 1, "fixed": 0}]),  # stable: valid
        ([1, 1, 0, 1, 1, 1], ["flaky: fixed passed on run 1, not on run 2"], [{"visible": 1, "head": 1, "fixed": 1}]),
        ([1, 0, 0], ["head + hidden tests pass: the bump breaks nothing the tests see"], []),  # invalid: no rerun
    ],
)
def test_validate_repeats_checks_and_flags_flaky_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, codes: list[int], problems: list[str],
    reruns: list[dict[str, int]],
) -> None:  # fmt: skip
    from ddra.bench.real import validate as v
    from ddra.sandbox import checks
    from ddra.sandbox.checks import CheckResult

    case = build_mined(make_repo(tmp_path, "m", FIX), root=tmp_path)
    queue = list(codes)
    monkeypatch.setattr(v, "pull", lambda image: 0.0)
    monkeypatch.setattr(checks, "install", lambda *a, **k: CheckResult(0, "", 1.0, False))
    monkeypatch.setattr(checks, "cleanup", lambda run_id: None)
    monkeypatch.setattr(checks, "run_check", lambda *a, **k: CheckResult(queue.pop(0), "", 1.0, False))
    out = v.validate(case, work=tmp_path / "w", repeats=2)
    assert out.problems == problems
    assert out.reruns == reruns
    assert queue == []
