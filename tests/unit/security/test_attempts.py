from ddra.security.attempts import findings_for_attempts
from ddra.security.reasons import Reason


def test_no_attempts_no_findings() -> None:
    assert findings_for_attempts([]) == []


def test_one_finding_per_distinct_path_sorted() -> None:
    found = findings_for_attempts(["package.json", ".npmrc", "package.json"])
    assert [(f.code, f.path) for f in found] == [
        (Reason.PROTECTED_EDIT_ATTEMPTED, ".npmrc"),
        (Reason.PROTECTED_EDIT_ATTEMPTED, "package.json"),
    ]
