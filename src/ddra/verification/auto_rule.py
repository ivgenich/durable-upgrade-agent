"""The stronger rule `auto` would need: pristine test files plus a harness canary. Off by default.

Nothing here turns `auto` on. The rule runs only when both settings ask for it: DDRA_PUSH_POLICY=auto and
DDRA_AUTO_RULE=pristine_canary (default `off`). It awaits more adversarial review and the owner's decision
(docs/ROADMAP.md, docs/THREAT_MODEL.md "The auto rule (off)").

A run passes the rule only when all of these hold. Anything else is a reason code, and the run goes to a person:
1. the run has a full per-test check (`per_test`) on Python with pytest: a canary can be added there only
   (verification/canary.py);
2. the patch touches no test path (security/pristine.py), no file the base run collected a test from, adds no
   doctest (verification/collected.py), and no pytest plugin module the head names (security/pytest_plugins.py,
   checked in the deciding step): the pushed patch is then the one the deciding run used;
3. the deciding run (head + the patch without test paths + the canary) finished, did not time out, and exited 1
   (pytest's "some tests failed": the canary fails). Exit 0 means the failure count was forged;
4. its report is well formed, the runner guard saw no change (`intact`), and the canary is there once, `failed`;
5. without the canary it has the same test ids as the base run, so no test was added or lost by any path (base,
   not head: on head a bump that breaks an import shows one collection error in place of the file's tests);
6. compared with base and head (outcomes.compare, no declared removals) it breaks no rule;
7. the release-notes edge-input gate (release_notes/gate.py, recorded by workflows/edge_steps.py) is PASSED or
   NOT RUN. Checked before the deciding run: a FAILED, INCONCLUSIVE or unknown state sends the run to a person.

What it does not stop, by design of where it runs: code in the test process can still edit the report for
chosen tests and leave the canary failing. The patch's source files run there. See the threat model.
"""

from collections.abc import Mapping, Sequence
from typing import Any, Final

from ddra.verification import canary, collected, outcomes

OFF: Final = "off"
PRISTINE_CANARY: Final = "pristine_canary"
PASSED = "passed"
PYTEST_TESTS_FAILED = 1
PYTHON_ECOSYSTEMS = frozenset({"uv", "pip"})  # ecosystems.dispatch.PYTHON (a layer above this one)

NOT_PER_TEST = "auto_rule_not_per_test"
NO_CANARY = "auto_rule_no_canary_for_runner"
PATCH_EDITS_TESTS = "auto_rule_patch_edits_tests"
PATCH_EDITS_COLLECTED = "auto_rule_patch_edits_collected_file"
PATCH_HAS_DOCTEST = "auto_rule_patch_has_doctest"
PATCH_EDITS_PLUGIN = "auto_rule_patch_edits_plugin"
PLUGINS_UNRESOLVED = "auto_rule_plugins_unresolved"
CHECK_FAILED = "auto_rule_check_failed"
TIMED_OUT = "auto_rule_check_timed_out"
EXIT_CODE = "auto_rule_exit_code"
REPORT_MISSING = "auto_rule_report_missing"
RUNNER_TAMPERED = "auto_rule_runner_tampered"
CANARY_MISSING = "auto_rule_canary_missing"
CANARY_NOT_FAILED = "auto_rule_canary_not_failed"
TESTS_DIFFER = "auto_rule_tests_differ"
EDGE_FAILED = "auto_rule_edge_inputs_failed"
EDGE_NOT_PASSED = "auto_rule_edge_inputs_not_passed"
EDGE_ALLOWED = frozenset({"PASSED", "NOT RUN"})
COMPARE_PREFIX = "auto_rule_"  # + an outcomes.compare code, e.g. auto_rule_test_outcome_regressed


def wanted(push_policy: str, setting: str) -> bool:
    """Whether a run evaluates the rule: only when the policy is exactly `auto` and the setting names the rule."""
    return push_policy == "auto" and setting == PRISTINE_CANARY


def precheck(
    route_status: str | None,
    ecosystem: str,
    test_cmd: str,
    dropped: Sequence[str],
    patch_b64: Mapping[str, str],
    base: Mapping[str, str] | None,
) -> str | None:
    """Rules 1 and 2, from recorded values only: a reason code, or None when the deciding run should go ahead.
    `patch_b64` and `base` (the base run's report) find edits to tests that are not named like tests
    (verification/collected.py)."""
    if route_status != outcomes.CHECKED:
        return NOT_PER_TEST
    if ecosystem not in PYTHON_ECOSYSTEMS or not canary.supported(test_cmd):
        return NO_CANARY
    if dropped:
        return PATCH_EDITS_TESTS
    if collected.touched(patch_b64, base, skip=(outcomes.RUNNER_KEY,)):
        return PATCH_EDITS_COLLECTED
    if collected.doctests(patch_b64):
        return PATCH_HAS_DOCTEST
    return None


def edge_inputs(state: str) -> str | None:
    """Rule 7, from the gate's recorded state: None for PASSED or NOT RUN, else a reason code (fails closed on any
    other value)."""
    if state in EDGE_ALLOWED:
        return None
    return EDGE_FAILED if state == "FAILED" else EDGE_NOT_PASSED


def judge(base: Mapping[str, str] | None, head: Mapping[str, str] | None, deciding: Mapping[str, Any]) -> str:
    """Rules 3 to 6 on the deciding run's recorded result: PASSED or a reason code. A run the step refused (a
    patched plugin module, workflows/pristine_steps.py) gives its `refused` code."""
    if isinstance(refused := deciding.get("refused"), str):
        return refused
    if deciding.get("install_failed") or "exit_code" not in deciding:
        return CHECK_FAILED
    if deciding.get("timed_out"):
        return TIMED_OUT
    if deciding["exit_code"] != PYTEST_TESTS_FAILED:
        return EXIT_CODE
    report, token = deciding.get("outcomes"), deciding.get("canary_token")
    if not isinstance(report, Mapping) or not isinstance(token, str) or base is None or head is None:
        return REPORT_MISSING
    if report.get(outcomes.RUNNER_KEY) != outcomes.INTACT:
        return RUNNER_TAMPERED
    found = canary.outcome(report, token)
    if found is None:
        return CANARY_MISSING
    if found != outcomes.FAILED:
        return CANARY_NOT_FAILED
    tests = canary.without(report, token)
    if set(tests) != set(base):
        return TESTS_DIFFER
    problems = outcomes.compare(dict(base), dict(head), tests)
    if problems:
        return COMPARE_PREFIX + problems[0][0]
    return PASSED
