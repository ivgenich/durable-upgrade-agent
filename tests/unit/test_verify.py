import pytest

from ddra.sandbox.checks import CheckResult
from ddra.verification.verify import decide

OK = CheckResult(0, "", 1.0, False)
FAIL = CheckResult(1, "", 1.0, False)
HUNG = CheckResult(124, "", 300.0, True)


@pytest.mark.parametrize(
    ("base", "head", "patched", "findings", "expected"),
    [
        (OK, FAIL, OK, [], ("accept", ())),
        (FAIL, FAIL, OK, [], ("not_applicable", ("base_already_red",))),
        (OK, OK, OK, [], ("not_applicable", ("nothing_to_fix",))),
        (OK, FAIL, FAIL, [], ("reject", ("still_failing",))),
        (OK, FAIL, None, [], ("reject", ("no_patch",))),
        (OK, FAIL, HUNG, [], ("reject", ("check_timed_out",))),
        (HUNG, FAIL, OK, [], ("needs_human", ("check_timed_out",))),
        (OK, FAIL, OK, ["test_suppressed", "test_suppressed"], ("needs_human", ("test_suppressed",))),
    ],
)
def test_decide(
    base: CheckResult,
    head: CheckResult,
    patched: CheckResult | None,
    findings: list[str],
    expected: tuple[str, tuple[str, ...]],
) -> None:
    d = decide(base=base, head=head, patched=patched, findings=findings)
    assert (d.verdict, d.reasons) == expected
