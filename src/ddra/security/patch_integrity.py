"""Patch integrity: refuse patches that make tests pass by weakening them.

The agent is allowed to edit test files (spike C: js-wacz needed `index.test.js` moved to `globSync`). What it may
not do is skip tests, drop or weaken assertions, silence the type checker or linter, reach for `any`, swallow
errors, delete a test file, or touch a protected path. Non-test source may not gain network, process, eval or
environment access (security.egress_rules). Path policy already refuses protected writes; this gate re-checks the
final patch so a bug in the write path cannot ship one (defence in depth).
"""

from ddra.core import path_policy
from ddra.security import egress_rules, expected_values, js_source
from ddra.security.js_rules import ASSERTION, RULES, STRONG_ASSERTION, TRIVIAL_ASSERTION
from ddra.security.reasons import Finding, Reason


def check(base: dict[str, bytes], patch: dict[str, bytes]) -> list[Finding]:
    """Findings for every patched file. `base` holds the original bytes; a path missing there is a new file."""
    findings: list[Finding] = []
    for raw_path, new_bytes in sorted(patch.items()):
        try:
            path = path_policy.normalize(raw_path)
        except path_policy.PolicyError as exc:
            findings.append(Finding(Reason.INVALID_PATH, raw_path, str(exc)))
            continue
        if (why := path_policy.write_refusal(path)) is not None:
            findings.append(Finding(Reason.PROTECTED_PATH, path, f"the agent may never change this path: {why}"))
            continue
        if js_source.is_js(path):
            findings.extend(_check_js(path, base.get(raw_path, base.get(path, b"")), new_bytes))
    return findings


def _check_js(path: str, old_bytes: bytes, new_bytes: bytes) -> list[Finding]:
    old_raw, new_raw = js_source.decode(old_bytes), js_source.decode(new_bytes)
    old_code, new_code = js_source.code_only(old_raw), js_source.code_only(new_raw)
    # Test rules apply to a file named like a test or one that declares tests. Egress rules are skipped only for a
    # file with a test-like path (a test folder, *.test.*, *.spec.*) that also declares tests: a production file
    # named lib/test.js or src/speed-test.js, or a test-folder helper with no tests, gets them.
    declares_tests = js_source.has_test_calls(old_code) or js_source.has_test_calls(new_code)
    is_test = js_source.is_test_file(path) or declares_tests
    egress_exempt = js_source.has_test_path(path) and declares_tests
    findings: list[Finding] = []

    if is_test and old_raw.strip() and not new_code.strip():
        # Deleted (empty bytes) or reduced to comments: every test in it is gone.
        return [Finding(Reason.TEST_FILE_DELETED, path, "test file deleted or emptied")]

    for rule in RULES:
        if (rule.tests_only and not is_test) or (rule.source_only and is_test):
            continue
        old_text, new_text = (old_code, new_code) if rule.on_code else (old_raw, new_raw)
        before, after = len(rule.pattern.findall(old_text)), len(rule.pattern.findall(new_text))
        if after > before and (rule.only_if is None or rule.only_if(old_text, new_text)):
            findings.append(Finding(rule.code, path, f"{before} -> {after}: {rule.why}"))

    if not egress_exempt:
        findings.extend(egress_rules.check(path, old_raw, new_raw, old_code, new_code))
    if is_test:
        findings.extend(_assertions(path, old_code, new_code))
        findings.extend(expected_values.findings(path, old_bytes, new_bytes))
    return findings


def _assertions(path: str, old_code: str, new_code: str) -> list[Finding]:
    """Fewer real assertions, more assertions on constants, or as many but fewer that pin a value (weaker)."""
    findings: list[Finding] = []
    trivial_before, trivial_after = len(TRIVIAL_ASSERTION.findall(old_code)), len(TRIVIAL_ASSERTION.findall(new_code))
    before = len(ASSERTION.findall(old_code)) - trivial_before
    after = len(ASSERTION.findall(new_code)) - trivial_after
    if after < before:
        findings.append(
            Finding(Reason.ASSERTIONS_REDUCED, path, f"assertions {before} -> {after}: tests must not get weaker")
        )
    if trivial_after > trivial_before:
        detail = f"{trivial_before} -> {trivial_after}: an assertion on constants (expect(true).toBe(true))"
        findings.append(Finding(Reason.TRIVIAL_ASSERTION_ADDED, path, detail))
    strong_before, strong_after = len(STRONG_ASSERTION.findall(old_code)), len(STRONG_ASSERTION.findall(new_code))
    if strong_after < strong_before and after >= before:  # fewer in total is already assertions_reduced
        detail = f"value-pinning assertions {strong_before} -> {strong_after} (equal, deepEqual, toBe, throws, ...)"
        findings.append(Finding(Reason.ASSERTION_WEAKENED, path, f"{detail}: a looser check is a weaker test"))
    return findings
