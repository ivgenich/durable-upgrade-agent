"""The shadow ledger is append-only and pre-registered: a repair needs an earlier case line, once, before any grade."""

from pathlib import Path

import pytest

from ddra.shadow import ledger
from ddra.shadow.ledger import CaseRecord, LedgerError, RepairRecord

HEAD = "a" * 40


def case(pr: int = 1, head: str = HEAD) -> CaseRecord:
    return CaseRecord(case_id=ledger.case_id("o/r", pr, head), ecosystem="npm", repo="o/r", pr=pr, base_sha="b" * 40,
                      head_sha=head, package="ky", from_version="1.0.0", to_version="2.0.0", failing_checks=["test"],
                      licence="MIT", pr_url=f"https://github.com/o/r/pull/{pr}",
                      discovered_at="2026-12-16T00:00:00Z")  # fmt: skip


def repair(cid: str) -> RepairRecord:
    return RepairRecord(case_id=cid, ran_at="2026-12-16T01:00:00Z", model="mock", patch_path=None, patch_sha256=None,
                        gates={}, end_state="NEEDS_HUMAN", cost_usd=0.0)  # fmt: skip


def test_case_id_shape() -> None:
    assert ledger.case_id("o/r", 7, HEAD) == "o/r#7@aaaaaaaaaaaa"


def test_append_and_read_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    c = case()
    assert ledger.append(path, [c]) == 1
    ledger.append(path, [repair(c.case_id), {"kind": "grade", "case_id": c.case_id, "label": "x"}])
    records = ledger.read(path)
    assert ledger.cases(records) == [c]
    assert set(ledger.repairs(records)) == {c.case_id}
    assert ledger.graded_ids(records) == {c.case_id}


def test_repair_needs_an_earlier_registration(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    with pytest.raises(LedgerError, match="no earlier line registered"):
        ledger.append(path, [repair(case().case_id)])
    assert not path.exists()


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ([repair(case().case_id)], "repaired twice"),
        ([{"kind": "grade", "case_id": case().case_id}, repair(case().case_id)], "after it was graded"),
        ([case()], "registered twice"),
    ],
)
def test_order_rules(tmp_path: Path, extra: list[object], message: str) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger.append(path, [case(), repair(case().case_id)] if message != "after it was graded" else [case()])
    before = path.read_text()
    with pytest.raises(LedgerError, match=message):
        ledger.append(path, extra)  # type: ignore[arg-type]
    assert path.read_text() == before  # nothing written when the check fails


def test_append_only_against_published() -> None:
    first = ledger.dumps(case(1))
    second = first + ledger.dumps(case(2))
    ledger.check_append_only(first, second)
    with pytest.raises(LedgerError, match="changed or lost"):
        ledger.check_append_only(second, first)  # a line removed
    with pytest.raises(LedgerError, match="changed or lost"):
        ledger.check_append_only(second, ledger.dumps(case(2)) + ledger.dumps(case(1)))  # reordered
    with pytest.raises(LedgerError, match="not complete"):
        ledger.check_append_only(first, second.rstrip("\n"))


def test_bad_lines_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    path.write_text('{"kind": "other"}\n')
    with pytest.raises(LedgerError, match="unknown kind"):
        ledger.read(path)
    path.write_text("not json\n")
    with pytest.raises(LedgerError, match="not JSON"):
        ledger.read(path)
