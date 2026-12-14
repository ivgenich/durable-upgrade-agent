"""Patch integrity for Python: refuse patches that make pytest pass by weakening the tests or stubbing the code.

The pytest counterpart of security.patch_integrity. Per patched file: the Python write allowlist again (defence in
depth: the canonical tree already refused those writes), the py_rules counted base vs patch, fewer or weaker
assertions in a test, a test file deleted or emptied, network/process/eval/environment access added to non-test
source, a `monkeypatch` / `mock.patch` aimed at the project's own modules added to a test (the code under test
swapped for a stub), non-ASCII characters added to code (Python folds look-alike letters into ASCII names), and new
files that shadow a package: any new `__init__.py`, or a new module named like the bumped package.
"""

import re
from collections import Counter
from collections.abc import Collection, Mapping
from pathlib import PurePosixPath

from ddra.approval.hidden_chars import is_hidden
from ddra.ecosystems.python import paths
from ddra.sandbox import path_policy
from ddra.security import lookalikes
from ddra.security.py_rules import ASSERTION, EGRESS, RULES, STRONG_ASSERTION, TRIVIAL_ASSERTION
from ddra.security.py_source import code_only, declares_tests, decode, is_python, is_test_path
from ddra.security.reasons import Finding, Reason

# monkeypatch.setattr("pkg.mod.fn", ...), monkeypatch.setattr(pkg.mod, "fn", ...), mock.patch("pkg.fn"),
# patch.object(pkg, "fn"): the first name of the target is compared with the project's own top-level modules.
_PATCH_TARGET = re.compile(
    r"\b(?:monkeypatch[ \t]*\.[ \t]*(?:setattr|delattr|setitem)|patch(?:[ \t]*\.[ \t]*object)?)[ \t]*\([ \t]*"
    r"[\"']?([A-Za-z_][A-Za-z0-9_]{0,100})"
)


def module_name(package: str) -> str:
    """The import name a distribution most likely installs (`python-dateutil` -> `python_dateutil`)."""
    return re.sub(r"[-.]+", "_", package).lower()


def project_modules(files: Collection[str]) -> set[str]:
    """Top-level importable names of the project: packages and modules at the root or under src/."""
    found: set[str] = set()
    for path in files:
        parts = PurePosixPath(path).parts
        if parts and parts[0] == "src":
            parts = parts[1:]
        if not parts or any(p.startswith(".") for p in parts) or parts[0] in ("tests", "test", "docs"):
            continue
        if len(parts) == 1 and parts[0].endswith(".py"):
            found.add(parts[0][:-3])
        elif len(parts) > 1 and parts[-1] == "__init__.py":
            found.add(parts[0])
    return found


def check(
    base: Mapping[str, bytes],
    patch: Mapping[str, bytes],
    *,
    bumped: Collection[str] = (),
    modules: Collection[str] = (),
) -> list[Finding]:
    """Findings for every patched file. `base`: original bytes (a missing path is a new file). `bumped`: the bumped
    distributions. `modules`: the project's own top-level module names (project_modules)."""
    findings: list[Finding] = []
    shadow = {module_name(b) for b in bumped}
    for raw, new in sorted(patch.items()):
        try:
            path = path_policy.normalize(raw)
        except path_policy.PolicyError as exc:
            findings.append(Finding(Reason.INVALID_PATH, raw, str(exc)))
            continue
        if (why := paths.write_refusal(path)) is not None:
            findings.append(Finding(Reason.PROTECTED_PATH, path, f"the agent may never change this path: {why}"))
            continue
        old = base.get(raw, base.get(path))
        if old is None:
            findings.extend(_shadowing(path, shadow))
        if is_python(path):
            findings.extend(_check_py(path, old or b"", new, set(modules)))
    return findings


def _shadowing(path: str, bumped_modules: set[str]) -> list[Finding]:
    parts = PurePosixPath(path).parts
    top = parts[1:] if parts and parts[0] == "src" else parts
    if parts[-1] == "__init__.py":
        return [Finding(Reason.PACKAGE_SHADOWED, path, "a new __init__.py can shadow an installed package")]
    name = top[0].removesuffix(".py") if top else ""
    if name.lower() in bumped_modules:
        return [Finding(Reason.PACKAGE_SHADOWED, path, f"a new module named like the bumped package ({name})")]
    return []


def _check_py(path: str, old_bytes: bytes, new_bytes: bytes, modules: set[str]) -> list[Finding]:
    old_raw, new_raw = decode(old_bytes), decode(new_bytes)
    old_code, new_code = code_only(old_raw), code_only(new_raw)
    is_test = is_test_path(path) or declares_tests(old_code) or declares_tests(new_code)
    if is_test and old_raw.strip() and not new_code.strip():
        return [Finding(Reason.TEST_FILE_DELETED, path, "test file deleted or emptied")]
    findings: list[Finding] = []
    for rule in RULES:
        if rule.tests_only and not is_test:
            continue
        old_text, new_text = (old_code, new_code) if rule.on_code else (old_raw, new_raw)
        before, after = len(rule.pattern.findall(old_text)), len(rule.pattern.findall(new_text))
        if after > before:
            findings.append(Finding(rule.code, path, f"{before} -> {after}: {rule.why}"))
    if is_test:
        findings.extend(_assertions(path, old_code, new_code))
        stubs_before, stubs_after = _stubs(old_raw, modules), _stubs(new_raw, modules)
        if stubs_after > stubs_before:
            detail = f"{stubs_before} -> {stubs_after}: a monkeypatch or mock.patch of the project's own code"
            findings.append(Finding(Reason.MODULE_STUBBED, path, detail))
    elif len(EGRESS.findall(new_code)) > len(EGRESS.findall(old_code)):
        detail = "network, process, eval or environment access added to non-test source"
        findings.append(Finding(Reason.EGRESS_ADDED, path, detail))
    added = Counter(_code_chars(new_code)) - Counter(_code_chars(old_code))
    if added:
        detail = f"non-ASCII characters in code (not in a string or comment): {lookalikes.describe(list(added))}"
        findings.append(Finding(Reason.HIDDEN_CHARS, path, detail))
    return findings


def _code_chars(code: str) -> list[str]:
    return [ch for ch in code if not ch.isascii() and not is_hidden(ch)]


def _stubs(text: str, modules: set[str]) -> int:
    return sum(1 for m in _PATCH_TARGET.finditer(text) if m[1] in modules)


def _assertions(path: str, old_code: str, new_code: str) -> list[Finding]:
    findings: list[Finding] = []
    trivial_before, trivial_after = len(TRIVIAL_ASSERTION.findall(old_code)), len(TRIVIAL_ASSERTION.findall(new_code))
    before = len(ASSERTION.findall(old_code)) - trivial_before
    after = len(ASSERTION.findall(new_code)) - trivial_after
    if after < before:
        findings.append(
            Finding(Reason.ASSERTIONS_REDUCED, path, f"assertions {before} -> {after}: tests must not get weaker")
        )
    if trivial_after > trivial_before:
        detail = f"{trivial_before} -> {trivial_after}: an assertion on constants (assert True)"
        findings.append(Finding(Reason.TRIVIAL_ASSERTION_ADDED, path, detail))
    strong_before, strong_after = len(STRONG_ASSERTION.findall(old_code)), len(STRONG_ASSERTION.findall(new_code))
    if strong_after < strong_before and after >= before:
        detail = f"value-pinning assertions {strong_before} -> {strong_after} (==, is, in, assertEqual, raises, ...)"
        findings.append(Finding(Reason.ASSERTION_WEAKENED, path, f"{detail}: a looser check is a weaker test"))
    return findings
