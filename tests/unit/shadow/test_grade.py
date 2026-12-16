import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from ddra.shadow import grade
from ddra.shadow import ledger as shadow_ledger
from tests.unit.shadow.fakes import (
    OUR_PATCH,
    REPO,
    FakeGh,
    FakeSandbox,
    case_record,
    merged_with_fix,
    repair_record,
    store_patch,
    write_ledger,
)

NOW = datetime(2026, 12, 20, tzinfo=UTC)
LISTING = f"repos/{REPO}/pulls?state=all&sort=created&direction=desc&per_page=100"


def _setup(tmp_path: Path, *, patch: dict[str, str] | None = OUR_PATCH, **case: Any) -> tuple[Path, dict[str, Any]]:
    c = case_record(**case)
    rel, sha = store_patch(tmp_path, f"p{c['pr']}", patch) if patch is not None else (None, None)
    ledger = tmp_path / shadow_ledger.LEDGER
    write_ledger(ledger, [c, repair_record(c["case_id"], rel, sha)])
    return ledger, c


def _run(tmp_path: Path, ledger: Path, gh: FakeGh, sandbox: FakeSandbox) -> list[tuple[str, grade.Label]]:
    return grade.run(ledger=ledger, repo_root=tmp_path, gh=gh, sandbox=sandbox, now=lambda: NOW)


def _grades(ledger: Path) -> list[dict[str, Any]]:
    return [r for r in shadow_ledger.read_dicts(ledger) if r["kind"] == "grade"]


def test_correct_patch_is_graded_on_the_human_fix_tests(tmp_path: Path) -> None:
    ledger, c = _setup(tmp_path)
    sandbox = FakeSandbox(tmp_path / "work")
    [(cid, label)] = _run(tmp_path, ledger, FakeGh(merged_with_fix()), sandbox)
    assert (cid, label.outcome) == (c["case_id"], "correct")
    assert sandbox.validated[1] == OUR_PATCH  # the stored bytes, not a new repair
    [g] = _grades(ledger)
    assert g == {
        "kind": "grade",
        "case_id": c["case_id"],
        "graded_at": "2026-12-20T00:00:00Z",
        "outcome": "correct",
        "reason": "our patch + hidden tests pass",
        "human_fix_ref": f"https://github.com/{REPO}/commit/{'c' * 40}",
        "hidden_tests": 1,
        "evidence_path": "results/shadow/grades/shadow__octo__widget__7__bbbbbbbbbbbb.json",
    }
    evidence = json.loads((tmp_path / g["evidence_path"]).read_text())
    assert evidence["patch"]["fixed"]["exit_code"] == 0
    assert "tail" not in evidence["patch"]["fixed"]  # no upstream test output in committed files


def test_incorrect_patch(tmp_path: Path) -> None:
    ledger, _ = _setup(tmp_path)
    [(_, label)] = _run(tmp_path, ledger, FakeGh(merged_with_fix()), FakeSandbox(tmp_path / "w", ours_pass=False))
    assert label.outcome == "incorrect"
    assert "fail" in label.reason
    assert _grades(ledger)[0]["outcome"] == "incorrect"


@pytest.mark.parametrize(
    ("sandbox_kw", "answers", "patch", "expect"),
    [
        ({"hidden": ()}, merged_with_fix(), OUR_PATCH, "no hidden tests"),
        ({"case_valid": False}, merged_with_fix(), OUR_PATCH, "case not valid in the sandbox"),
        ({}, merged_with_fix(), None, "stored no patch"),
        (
            {},
            {
                f"repos/{REPO}/pulls/7": {"state": "closed"},
                LISTING: [
                    {"number": 9, "title": "Bump left-pad from 1.0.0 to 2.1.0", "user": {"login": "dependabot[bot]"}}
                ],
            },
            OUR_PATCH,
            "superseded",
        ),
    ],
)
def test_not_gradeable_is_recorded_with_its_reason(
    tmp_path: Path, sandbox_kw: dict[str, Any], answers: dict[str, Any], patch: Any, expect: str
) -> None:
    ledger, _ = _setup(tmp_path, patch=patch)
    [(_, label)] = _run(tmp_path, ledger, FakeGh(answers), FakeSandbox(tmp_path / "w", **sandbox_kw))
    assert label.outcome == "not_gradeable"
    assert expect in label.reason
    [g] = _grades(ledger)
    assert g["outcome"] == "not_gradeable"
    assert expect in g["reason"]


def test_python_case_is_not_gradeable_without_reading_github(tmp_path: Path) -> None:
    ledger, _ = _setup(tmp_path, ecosystem="python")
    gh = FakeGh({})
    [(_, label)] = _run(tmp_path, ledger, gh, FakeSandbox(tmp_path / "w"))
    assert label.outcome == "not_gradeable"
    assert gh.paths == []


def test_patch_hash_mismatch_is_not_gradeable(tmp_path: Path) -> None:
    ledger, _ = _setup(tmp_path)
    (tmp_path / "results/shadow/patches/p7.json").write_text(json.dumps({"src/index.js": "changed later\n"}))
    [(_, label)] = _run(tmp_path, ledger, FakeGh(merged_with_fix()), FakeSandbox(tmp_path / "w"))
    assert label.outcome == "not_gradeable"
    assert "sha256" in label.reason


@pytest.mark.parametrize(
    ("gh", "expect"),
    [
        (FakeGh({f"repos/{REPO}/pulls/7": {"state": "open", "merged_at": None}}), "still open"),
        (FakeGh({}, fail=True), "GitHub could not be read"),
    ],
)
def test_pending_writes_nothing(tmp_path: Path, gh: FakeGh, expect: str) -> None:
    ledger, _ = _setup(tmp_path)
    before = ledger.read_bytes()
    [(_, label)] = _run(tmp_path, ledger, gh, FakeSandbox(tmp_path / "w"))
    assert label.outcome == "pending"
    assert expect in label.reason
    assert ledger.read_bytes() == before
    assert not (tmp_path / grade.GRADES).exists()


def test_sandbox_error_leaves_the_case_pending(tmp_path: Path) -> None:
    ledger, _ = _setup(tmp_path)

    class Broken(FakeSandbox):
        def build(self, case: dict[str, Any], fix_sha: str) -> Any:
            raise RuntimeError("docker is down")

    [(_, label)] = _run(tmp_path, ledger, FakeGh(merged_with_fix()), Broken(tmp_path / "w"))
    assert label.outcome == "pending"
    assert "docker is down" in label.reason
    assert _grades(ledger) == []


def test_append_only_and_never_regraded(tmp_path: Path) -> None:
    ledger, c = _setup(tmp_path)
    before = ledger.read_bytes()
    sandbox = FakeSandbox(tmp_path / "w")
    _run(tmp_path, ledger, FakeGh(merged_with_fix()), sandbox)
    after = ledger.read_bytes()
    assert after.startswith(before)
    assert after.count(b"\n") == before.count(b"\n") + 1
    # A later run, even with a different answer from GitHub, neither grades again nor touches the ledger.
    assert _run(tmp_path, ledger, FakeGh({}, fail=True), FakeSandbox(tmp_path / "w2", ours_pass=False)) == []
    assert ledger.read_bytes() == after
    with pytest.raises(shadow_ledger.LedgerError, match="already graded"):
        shadow_ledger.append_grade(ledger, grade.record_for(c["case_id"], grade.Label("incorrect", "x"), "e", NOW))


def test_unrepaired_case_is_not_looked_at(tmp_path: Path) -> None:
    ledger = tmp_path / shadow_ledger.LEDGER
    write_ledger(ledger, [case_record()])
    gh = FakeGh({})
    assert _run(tmp_path, ledger, gh, FakeSandbox(tmp_path / "w")) == []
    assert gh.paths == []
    with pytest.raises(shadow_ledger.LedgerError, match="no repair record"):
        shadow_ledger.append_grade(
            ledger, grade.record_for(case_record()["case_id"], grade.Label("correct", "x"), "e", NOW)
        )


def test_incomplete_last_line_is_refused(tmp_path: Path) -> None:
    ledger, _ = _setup(tmp_path)
    ledger.write_text(ledger.read_text() + '{"kind": "grade"')
    with pytest.raises(shadow_ledger.LedgerError, match="not complete"):
        shadow_ledger.read_dicts(ledger)


def test_patch_evidence_names_our_patch(tmp_path: Path) -> None:
    ledger, _ = _setup(tmp_path)
    _run(tmp_path, ledger, FakeGh(merged_with_fix()), FakeSandbox(tmp_path / "w", ours_pass=False))
    evidence = json.loads((tmp_path / _grades(ledger)[0]["evidence_path"]).read_text())
    assert evidence["patch"]["problems"] == ["our patch + hidden tests fail (rc 1)"]
    assert evidence["human"]["ok"] is True
