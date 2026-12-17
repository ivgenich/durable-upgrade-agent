"""Repair picks registered cases in ledger order, stops at the night cap, writes each result once, and never repairs a
case twice or after it was graded."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from ddra.bench.real.build import OutOfScopeError
from ddra.bench.real.mined.files import Changed
from ddra.bench.records import Outcome, RunRecord
from ddra.shadow import build, ledger, repair
from ddra.shadow.caps import Caps
from ddra.shadow.ledger import CaseRecord

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
FINDINGS: dict[str, list[str] | None] = {"patch_integrity": [], "test_outcomes": None, "untouched_importers": ["x"]}


def case(pr: int, discovered: str = "2026-12-16T03:00:00Z", ecosystem: str = "npm") -> CaseRecord:
    head = f"{pr:x}".rjust(40, "a")
    return CaseRecord(case_id=ledger.case_id("o/r", pr, head), ecosystem=ecosystem, repo="o/r", pr=pr,  # type: ignore[arg-type]
                      base_sha="b" * 40, head_sha=head, package="ky", from_version="1", to_version="2",
                      failing_checks=["test"], licence="MIT", pr_url="u", discovered_at=discovered)  # fmt: skip


def run_record(usd: float, gates: bool = True) -> RunRecord:
    return RunRecord(schema_version="1", run_id="r", case_id="c", suite="real", provider="anthropic", model="m",
                     effort="medium", pricing_version="p", started_at=NOW,
                     outcome=Outcome.PATCH_PROPOSED if gates else Outcome.NEEDS_HUMAN, reason_codes=[],
                     gates_passed=gates, hidden_tests_pass=None, visible_before_rc=1, visible_after_rc=0, llm_calls=2,
                     tool_calls=3, input_tokens=1, output_tokens=1, cache_read_tokens=0, cache_write_tokens=0, usd=usd,
                     edited_files=["index.js"], findings_by_gate=FINDINGS)  # fmt: skip


def fake_attempt(usd: float, calls: list[str]) -> repair.Attempt:
    def attempt(record: CaseRecord) -> tuple[RunRecord, dict[str, bytes], dict[str, bytes]]:
        calls.append(record.case_id)
        return run_record(usd), {"index.js": b"a\nbroken\n"}, {"index.js": b"a\nfixed\n"}

    return attempt


def test_to_repair_order_age_and_ecosystem() -> None:
    old, young, py = case(1, "2026-12-13T00:00:00Z"), case(2), case(3, ecosystem="python")
    graded = case(4)
    records: list[ledger.Record] = [old, young, py, graded, {"kind": "grade", "case_id": graded.case_id}]
    assert repair.to_repair(records, NOW) == [young]
    assert repair.to_repair(records, NOW, max_age_hours=200) == [old, young]


def test_repair_all_stops_at_the_night_cap(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger.append(path, [case(n) for n in range(1, 6)])
    calls: list[str] = []
    logs: list[str] = []
    done = repair.repair_all(path, fake_attempt(0.4, calls), patches=tmp_path / "p", model="m", caps=Caps(1.0, 0.5),
                             now=lambda: NOW, log=logs.append)  # fmt: skip
    # 0 + 0.5 fits, 0.4 + 0.5 fits, 0.8 + 0.5 does not: two cases, then stop
    assert len(done) == 2
    assert calls == [case(1).case_id, case(2).case_id]
    assert any("night cap" in line for line in logs)
    records = ledger.read(path)
    assert set(ledger.repairs(records)) == set(calls)
    first = ledger.repairs(records)[calls[0]]
    assert first.gates == {"all": "passed", "patch_integrity": "passed", "test_outcomes": "not_run",
                           "untouched_importers": "failed: x"}  # fmt: skip
    assert first.patch_path == "results/shadow/patches/o__r__1__aaaaaaaaaaaa.diff"
    assert (tmp_path / "p" / "o__r__1__aaaaaaaaaaaa.diff").read_text().count("+fixed") == 1
    # a second night repairs the rest, never the first two again
    calls.clear()
    repair.repair_all(path, fake_attempt(0.1, calls), patches=tmp_path / "p", model="m", caps=Caps(3.0, 0.5),
                      now=lambda: NOW, log=logs.append)  # fmt: skip
    assert calls == [case(n).case_id for n in (3, 4, 5)]


def test_a_failure_without_a_meter_is_charged_at_the_case_cap(tmp_path: Path) -> None:
    def broken(_record: CaseRecord) -> tuple[RunRecord, dict[str, bytes], dict[str, bytes]]:
        raise OutOfScopeError("bump changes yarn.lock")

    path = tmp_path / "ledger.jsonl"
    ledger.append(path, [case(1)])
    done = repair.repair_all(path, broken, patches=tmp_path / "p", model="claude-x", caps=Caps(3.0, 0.5),
                             now=lambda: NOW, log=lambda _l: None)  # fmt: skip
    assert done[0].end_state.startswith("ERROR: OutOfScopeError")
    assert done[0].cost_usd == 0.5
    assert done[0].patch_path is None


def test_a_patch_with_too_much_upstream_text_is_not_kept(tmp_path: Path) -> None:
    big = "".join(f"upstream line number {n} with text\n" for n in range(400)).encode()

    def attempt(_record: CaseRecord) -> tuple[RunRecord, dict[str, bytes], dict[str, bytes]]:
        return run_record(0.01), {"a.js": big}, {"a.js": b"x\n"}

    result = repair.repair_one(case(1), attempt, patches=tmp_path, model="m", caps=Caps(), now=NOW)
    assert result.patch_path is None
    assert "patch not kept" in result.end_state
    assert not list(tmp_path.iterdir())


def test_project_dir_of_the_bot_diff() -> None:
    assert (
        build.project_dir([Changed("package.json", "modified"), Changed("package-lock.json", "modified")], "npm") == ""
    )
    assert (
        build.project_dir([Changed("web/package.json", "modified"), Changed("web/yarn.lock", "modified")], "yarn")
        == "web"
    )
    with pytest.raises(OutOfScopeError, match="more than"):
        build.project_dir([Changed("package-lock.json", "modified"), Changed("src/a.js", "modified")], "npm")
    with pytest.raises(OutOfScopeError, match=r"not one yarn\.lock"):
        build.project_dir([Changed("package-lock.json", "modified")], "yarn")
    with pytest.raises(OutOfScopeError, match="not built here"):
        build.project_dir([Changed("uv.lock", "modified")], "python")


def test_the_night_cap_counts_what_the_same_day_already_spent(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger.append(path, [case(n) for n in range(1, 4)])
    earlier = repair.repair_one(case(1), fake_attempt(0.9, []), patches=tmp_path / "p", model="m", caps=Caps(),
                                now=datetime(2026, 12, 16, 1, 0, tzinfo=UTC))  # fmt: skip
    yesterday = repair.repair_one(case(2), fake_attempt(5.0, []), patches=tmp_path / "p", model="m", caps=Caps(),
                                  now=datetime(2026, 12, 15, 23, 0, tzinfo=UTC))  # fmt: skip
    ledger.append(path, [earlier, yesterday])
    assert repair.spent_today(ledger.read(path), NOW) == pytest.approx(0.9)
    calls: list[str] = []
    # cap 1.0, case cap 0.5: 0.9 already spent today, so a re-run the same day starts nothing
    done = repair.repair_all(path, fake_attempt(0.1, calls), patches=tmp_path / "p", model="m", caps=Caps(1.0, 0.5),
                             now=lambda: NOW, log=lambda _l: None)  # fmt: skip
    assert done == []
    assert calls == []


def test_build_stops_on_a_blocked_lockfile_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    from ddra.bench.real import git_fetch
    from ddra.shadow import lock_hosts

    def fetch(_url: str, _shas: list[str], src: Path) -> None:
        src.mkdir(parents=True)
        (src / "package.json").write_text(json.dumps({"name": "x"}))
        lock = {"lockfileVersion": 3, "packages": {"node_modules/xlsx": {"resolved": "https://cdn.sheetjs.com/x.tgz"}}}
        (src / "package-lock.json").write_text(json.dumps(lock))

    monkeypatch.setattr(build, "fetch_commits", fetch)
    monkeypatch.setattr(
        build,
        "diff_status",
        lambda *_a: [Changed("package-lock.json", "modified"), Changed("package.json", "modified")],
    )
    monkeypatch.setattr(git_fetch, "reset", lambda *_a: None)
    monkeypatch.setattr(build, "image_of", lambda *_a: ("node:20", "test"))
    with pytest.raises(lock_hosts.BlockedHostError) as caught:
        build.build(case(1), root=tmp_path)
    assert caught.value.hosts == ["cdn.sheetjs.com"]
