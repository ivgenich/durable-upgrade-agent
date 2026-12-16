"""PASS, FAIL and INCONCLUSIVE: the expected result is documented or the old version's, never invented."""

from ddra.release_notes.candidates import Candidate
from ddra.release_notes.classify import FAIL, INCONCLUSIVE, PASS, classify


def _c(*, documented: str | None = None, breaking: bool = False) -> Candidate:
    return Candidate(0, "3.0.0", 7, breaking, "f('a')", "f", ["a"], documented)


def _v(json: str) -> dict[str, str]:
    return {"kind": "value", "json": json}


def test_compatible_entry_uses_the_old_result() -> None:
    assert classify(_c(), _v('"a"'), _v('"a"')).classification == PASS
    case = classify(_c(), _v('"a"'), _v('"b"'))
    assert case.classification == FAIL
    assert case.expected == {"from": "old version", "result": _v('"a"')}
    assert case.actual == _v('"b"')
    assert case.to_dict()["source"] == {"version": "3.0.0", "line": 7, "breaking": False, "call": "f('a')"}


def test_throws_compare_by_error_name() -> None:
    threw = {"kind": "threw", "name": "TypeError"}
    assert classify(_c(), threw, dict(threw)).classification == PASS
    assert classify(_c(), threw, {"kind": "threw", "name": "RangeError"}).classification == FAIL


def test_documented_result_wins_even_on_breaking_entries() -> None:
    assert classify(_c(documented='"x"', breaking=True), None, _v('"x"')).classification == PASS
    case = classify(_c(documented='"x"'), _v('"x"'), _v('"y"'))
    assert (case.classification, case.expected["from"] if case.expected else None) == (FAIL, "documented")


def test_breaking_without_documented_result_is_inconclusive() -> None:
    case = classify(_c(breaking=True), _v('"a"'), _v('"b"'))
    assert case.classification == INCONCLUSIVE
    assert case.expected is None


def test_no_comparable_result_is_inconclusive() -> None:
    for old, new in [(None, _v("1")), ({"kind": "missing"}, _v("1")), (_v("1"), None), (_v("1"), {"kind": "timeout"})]:
        assert classify(_c(), old, new).classification == INCONCLUSIVE
