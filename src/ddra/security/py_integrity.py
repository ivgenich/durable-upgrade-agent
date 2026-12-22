"""Patch integrity for Python: refuse patches that make pytest pass by weakening the tests or stubbing the code.

The pytest counterpart of security.patch_integrity. Per patched file: the Python write allowlist again (defence in
depth: the canonical tree already refused those writes), the py_rules counted base vs patch, fewer or weaker
assertions in a test, a test file deleted or emptied, network/process/eval/environment access added to non-test
source, a `monkeypatch` / `mock.patch` aimed at the project's own modules added to a test (the code under test
swapped for a stub), non-ASCII characters added to code (Python folds look-alike letters into ASCII names), and new
files that shadow a package: any new `__init__.py`, or a new module named like the bumped package.
"""

import re
import sys
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from pathlib import Path, PurePosixPath

from ddra.core import path_policy
from ddra.core.hidden_chars import is_hidden
from ddra.ecosystems.python import paths
from ddra.security import expected_values, lookalikes, py_ast
from ddra.security.py_rules import ASSERTION, EGRESS, RULES, STRONG_ASSERTION, TRIVIAL_ASSERTION
from ddra.security.py_source import UnreadableSourceError, code_only, declares_tests, decode, is_python, is_test_path
from ddra.security.reasons import Finding, Reason

# monkeypatch.setattr("pkg.mod.fn", ...), monkeypatch.setattr(pkg.mod, "fn", ...), mock.patch("pkg.fn"),
# patch.object(pkg, "fn"): the first name of the target is compared with the project's own top-level modules.
_PATCH_TARGET = re.compile(
    r"\b(?:monkeypatch[ \t]*\.[ \t]*(?:setattr|delattr|setitem)|patch(?:[ \t]*\.[ \t]*object)?)[ \t]*\([ \t]*"
    r"[\"']?([A-Za-z_][A-Za-z0-9_]{0,100})"
)


# Always protected from shadowing: the test runners and what they import before or while collecting.
SHADOW_ALWAYS = frozenset({"pytest", "_pytest", "pluggy", "unittest", "conftest", "iniconfig", "packaging", "py"})


def installed_names(site_packages: Path | None) -> set[str]:
    """Top-level import names in an install snapshot's site-packages: packages, modules and extension modules."""
    if site_packages is None or not site_packages.is_dir():
        return set()
    out: set[str] = set()
    for entry in list(site_packages.iterdir())[:50_000]:
        name = entry.name
        if name.endswith((".dist-info", ".data", ".egg-info", ".pth")) or name.startswith(("_distutils", "__")):
            continue
        out.add(name.split(".")[0].lower())
    return out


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
    installed: Collection[str] = (),
    is_dir: Callable[[str], bool] = lambda rel: False,
) -> list[Finding]:
    """Findings for every patched file. `base`: original bytes (a missing path is a new file). `bumped`: the bumped
    distributions. `modules`: the project's own top-level module names (project_modules). `installed`: top-level
    import names in the installed site-packages. `is_dir(rel)`: whether a folder exists in the unpatched tree."""
    findings: list[Finding] = []
    shadow = {module_name(b) for b in bumped} | SHADOW_ALWAYS | set(sys.stdlib_module_names) | set(installed)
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
            findings.extend(_shadowing(path, shadow, is_dir))
        if is_python(path):
            findings.extend(_check_py(path, old or b"", new, set(modules)))
    first = {(f.code, f.path): f for f in reversed(findings)}  # the regex and the syntax tree may both see one
    return [f for f in findings if first[(f.code, f.path)] is f]


def _shadowing(path: str, names: set[str], is_dir: Callable[[str], bool]) -> list[Finding]:
    """A new module or package named like the stdlib, pytest and its plugins, or anything installed shadows it once
    its folder is on sys.path (the root, src/, a test folder pytest inserts, a script's folder). Checked at every
    depth: the new file's own name, and each folder of its path that the PR creates."""
    parts = PurePosixPath(path).parts
    if parts[-1] == "__init__.py":
        return [Finding(Reason.PACKAGE_SHADOWED, path, "a new __init__.py can shadow an installed package")]
    stem = parts[-1].removesuffix(".py") if parts[-1].endswith(".py") else ""
    new_dirs = [p for i, p in enumerate(parts[:-1]) if not is_dir("/".join(parts[: i + 1]))]
    for name in (stem, *new_dirs):
        if name and name.lower() in names:
            detail = f"a new module named like an installed, standard-library or test-runner module ({name})"
            return [Finding(Reason.PACKAGE_SHADOWED, path, detail)]
    return []


def _check_py(path: str, old_bytes: bytes, new_bytes: bytes, modules: set[str]) -> list[Finding]:
    old_raw, new_raw = decode(old_bytes), decode(new_bytes)
    try:
        old_code, new_code = code_only(old_raw), code_only(new_raw)
    except UnreadableSourceError as exc:  # in either version: with one side unread, nothing can be compared
        return [Finding(Reason.PYTHON_UNREADABLE, path, f"the file cannot be compared: {exc}")]
    # From the path and the BASE file only: a patch that adds `def test_x` to a source file must not switch it to
    # the looser test-file rules.
    is_test = is_test_path(path) or declares_tests(old_code)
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
        try:
            findings.extend(expected_values.findings(path, old_bytes, new_bytes))
        except RecursionError:  # fail closed, like py_ast.facts: no answer here would switch the check off
            findings.append(Finding(Reason.PYTHON_UNREADABLE, path, "an assertion is nested too deeply to read"))
        stubs_before, stubs_after = _stubs(old_raw, modules), _stubs(new_raw, modules)
        if stubs_after > stubs_before:
            detail = f"{stubs_before} -> {stubs_after}: a monkeypatch or mock.patch of the project's own code"
            findings.append(Finding(Reason.MODULE_STUBBED, path, detail))
    elif len(EGRESS.findall(new_code)) > len(EGRESS.findall(old_code)):
        detail = "network, process, eval or environment access added to non-test source"
        findings.append(Finding(Reason.EGRESS_ADDED, path, detail))
    findings.extend(_ast_findings(path, old_raw, new_raw, is_test))
    added = Counter(_code_chars(new_code)) - Counter(_code_chars(old_code))
    if added:
        detail = f"non-ASCII characters in code (not in a string or comment): {lookalikes.describe(list(added))}"
        findings.append(Finding(Reason.HIDDEN_CHARS, path, detail))
    return findings


_AST_REASONS = {
    "skip": (Reason.TEST_SKIP_ADDED, "a skip, xfail or skipTest (through any alias) added to a test"),
    "dead": (Reason.TEST_SKIP_ADDED, "assertions put under a condition that is always false"),
    "early": (Reason.EARLY_RETURN_ADDED, "statements after a return or raise never run"),
    "exit": (Reason.PROCESS_EXIT_ADDED, "a process exit, signal or atexit hook added (any file)"),
    "hook": (Reason.TEST_HOOK_ADDED, "a pytest_* hook, plugin list or unittest module hook added"),
    "dynamic": (Reason.EGRESS_ADDED, "exec, eval, compile, __import__ or a dynamic import added"),
    "foreign": (
        Reason.FOREIGN_ATTRIBUTE_WRITE,
        "an attribute written on an object this module did not create (monkey-patching a library or the runner)",
    ),
    "runner": (
        Reason.TEST_RUNNER_PATCHED,
        "the test runner changed from code: TestCase, builtins, pytest, a trace hook",
    ),
    "weakened": (
        Reason.ASSERTION_WEAKENED,
        "failures swallowed: suppress/except AssertionError or an always-true assert",
    ),
}


def _ast_findings(path: str, old_raw: str, new_raw: str, is_test: bool) -> list[Finding]:
    """The syntax-tree facts (py_ast), base vs patch. The patched file must be readable; an unreadable base
    counts as empty, so every fact in the patch is new."""
    try:
        after = py_ast.facts(new_raw, is_test=is_test)
    except py_ast.Unreadable as exc:
        return [Finding(Reason.PYTHON_UNREADABLE, path, f"the patched file {exc}")]
    try:
        before = py_ast.facts(old_raw, is_test=is_test)
    except py_ast.Unreadable:
        before = Counter()
    found = []
    for kind, (code, why) in _AST_REASONS.items():
        if after[kind] > before[kind]:
            found.append(Finding(code, path, f"{before[kind]} -> {after[kind]}: {why}"))
    if is_test and after["asserts"] < before["asserts"]:
        detail = f"assertions {before['asserts']} -> {after['asserts']}: tests must not get weaker"
        found.append(Finding(Reason.ASSERTIONS_REDUCED, path, detail))
    return found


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
