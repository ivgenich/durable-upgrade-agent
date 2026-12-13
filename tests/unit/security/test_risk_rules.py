import json

import pytest

from ddra.security.reasons import Finding, Reason
from ddra.security.risk_rules import (
    MAX_CHANGED_LINES,
    Bump,
    GateInput,
    Verdict,
    assess,
    changed_lines,
    decide,
    is_major,
)

LOCK = json.dumps({"lockfileVersion": 3, "packages": {"": {}}}).encode()
PKG = json.dumps({"scripts": {"test": "node --test"}}).encode()
SMALL = {"src/a.js": b"f()\n"}


def test_small_clean_patch_is_ok() -> None:
    decision = decide([], {"src/a.js": b"g()\n"}, SMALL, [Bump("glob", "9.3.5", "10.0.0")])
    assert decision.verdict is Verdict.OK
    assert decision.reasons == ()


def test_any_finding_needs_a_human() -> None:
    finding = Finding(Reason.TEST_SKIP_ADDED, "test/a.js", "x")
    decision = decide([finding], {}, SMALL, [])
    assert decision.verdict is Verdict.NEEDS_HUMAN
    assert decision.reasons == (finding,)


def test_too_many_files_is_too_large() -> None:
    patch = {f"src/f{i}.js": b"x\n" for i in range(11)}
    assert [f.code for f in decide([], {}, patch, []).reasons] == [Reason.PATCH_TOO_LARGE]
    assert decide([], {}, dict(list(patch.items())[:10]), []).verdict is Verdict.OK


def test_too_many_lines_is_too_large() -> None:
    at_limit = {"src/a.js": b"x\n" * MAX_CHANGED_LINES}
    assert decide([], {}, at_limit, []).verdict is Verdict.OK
    over = {"src/a.js": b"x\n" * (MAX_CHANGED_LINES + 1)}
    assert [f.code for f in decide([], {}, over, []).reasons] == [Reason.PATCH_TOO_LARGE]


def test_changed_lines_counts_adds_and_removes() -> None:
    assert changed_lines(b"a\nb\nc\n", b"a\nB\nc\nd\n") == 3
    assert changed_lines(b"a\n", b"a\n") == 0


def test_major_bump_of_sensitive_package_needs_human() -> None:
    reasons = decide([], {}, SMALL, [Bump("jsonwebtoken", "^8.5.1", "9.0.0")]).reasons
    assert [f.code for f in reasons] == [Reason.SENSITIVE_PACKAGE_MAJOR]


def test_minor_sensitive_bump_and_major_ordinary_bump_are_ok() -> None:
    bumps = [Bump("axios", "1.6.0", "1.7.2"), Bump("js-yaml", "3.14.1", "4.1.0")]
    assert decide([], {}, SMALL, bumps).verdict is Verdict.OK


@pytest.mark.parametrize(
    ("old", "new", "major"),
    [("1.2.3", "2.0.0", True), ("^1.2.3", "~1.9.0", False), ("0.1.0", "0.2.0", True), ("0.1.0", "0.1.9", False),
     ("v3", "4.0.0-beta.1", True), ("latest", "2.0.0", True)],
)  # fmt: skip
def test_is_major(old: str, new: str, major: bool) -> None:
    assert is_major(old, new) is major


def test_assess_runs_all_three_checks() -> None:
    inp = GateInput(
        base_tree={"test/a.js": b"it('x', f)\n"},
        patch={"test/a.js": b"it.only('x', f)\n"},
        base_lock=LOCK,
        head_lock=b"nope",
        base_pkg=PKG,
        head_pkg=json.dumps({"scripts": {"test": "true"}}).encode(),
        bumps=[Bump("express", "4.21.0", "5.0.0")],
    )
    decision = assess(inp)
    assert decision.verdict is Verdict.NEEDS_HUMAN
    assert [f.code for f in decision.reasons] == [
        Reason.TEST_SKIP_ADDED,
        Reason.LOCKFILE_MALFORMED,
        Reason.SCRIPTS_CHANGED,
        Reason.SENSITIVE_PACKAGE_MAJOR,
    ]
