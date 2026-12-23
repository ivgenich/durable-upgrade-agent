"""Reason codes shared by every gate, and the finding record they produce.

Codes are stable strings: they end up in run reports and PR comments, so renaming one is a breaking change.
"""

from dataclasses import dataclass
from enum import StrEnum


class Reason(StrEnum):
    # Patch integrity: the agent must fix code, not weaken the checks that judge it.
    TEST_SKIP_ADDED = "test_skip_added"
    ASSERTIONS_REDUCED = "assertions_reduced"
    SUPPRESSION_ADDED = "suppression_added"
    ANY_TYPE_ADDED = "any_type_added"
    EMPTY_CATCH_ADDED = "empty_catch_added"
    TEST_FILE_DELETED = "test_file_deleted"
    PROCESS_EXIT_ADDED = "process_exit_added"
    EARLY_RETURN_ADDED = "early_return_added"
    TRIVIAL_ASSERTION_ADDED = "trivial_assertion_added"
    ASSERTION_WEAKENED = "assertion_weakened"
    EXPECTED_VALUE_CHANGED = "expected_value_changed"  # an existing assertion now expects something else
    # Source behaviour: what non-test code may newly do (network, processes, eval, the environment).
    EGRESS_ADDED = "egress_added"
    PROTECTED_PATH = "protected_path"
    INVALID_PATH = "invalid_path"
    # Lockfile preflight: what the bump PR asks us to install.
    LOCKFILE_MALFORMED = "lockfile_malformed"
    LOCKFILE_UNSUPPORTED = "lockfile_unsupported"
    NON_REGISTRY_RESOLVED = "non_registry_resolved"
    INSTALL_SCRIPT = "install_script"
    MISSING_INTEGRITY = "missing_integrity"
    NON_REGISTRY_DEPENDENCY = "non_registry_dependency"  # a package.json range of link:, file:, git, a URL...
    DEPENDENCY_NOT_LOCKED = "dependency_not_locked"  # a workspace range yarn would resolve at install time
    YARNCLEAN_CHANGED = "yarnclean_changed"  # .yarnclean deletes files from node_modules during the install
    # package.json: what "the tests" mean must not move under us.
    PACKAGE_JSON_MALFORMED = "package_json_malformed"
    SCRIPTS_CHANGED = "scripts_changed"
    PACKAGE_MANAGER_CHANGED = "package_manager_changed"
    ENGINES_CHANGED = "engines_changed"
    WORKSPACE_SCAN_INCOMPLETE = "workspace_scan_incomplete"  # too many nested package.json files to check all
    # Registry config: a changed .npmrc or .yarnrc can redirect installs or inject options.
    NPMRC_CHANGED = "npmrc_changed"
    YARNRC_CHANGED = "yarnrc_changed"  # .yarnrc or .yarnrc.yml: the same risk for yarn, plus `yarn-path`
    # Risk rules.
    PATCH_TOO_LARGE = "patch_too_large"
    DIFF_TRUNCATED = "diff_truncated"
    LONG_LINE = "long_line"
    PATCH_BYTES_TOO_LARGE = "patch_bytes_too_large"
    HIDDEN_CHARS = "hidden_chars_added"
    SENSITIVE_PACKAGE_MAJOR = "sensitive_package_major"
    UNTOUCHED_IMPORTER = "untouched_importer"
    IMPORTER_SCAN_INCOMPLETE = "importer_scan_incomplete"
    OUT_OF_SCOPE_EDIT = "out_of_scope_edit"
    # Agent behaviour: what the model tried, even if the tool refused it.
    PROTECTED_EDIT_ATTEMPTED = "protected_edit_attempted"
    # Python (uv, pip): the ecosystem layer (ddra.ecosystems.python) and its gates.
    MIXED_ECOSYSTEM = "mixed_ecosystem"  # npm and Python manifests both at the repo root
    PROJECT_IN_SUBDIRECTORY = "project_in_subdirectory"  # the Python project is not at the repo root
    NO_PYTHON_LOCKFILE = "no_python_lockfile"  # no uv.lock and no pinned requirements file
    REQUIREMENTS_UNPINNED = "requirements_unpinned"  # a requirement is a range, not `==`
    REQUIREMENTS_OPTION_REFUSED = "requirements_option_refused"  # -e, --no-binary, --find-links, ... in a file
    REQUIREMENTS_ENCODING = "requirements_encoding"  # a BOM, a `# coding:` line or bytes that are not UTF-8
    UNSUPPORTED_PYTHON = "unsupported_python"  # requires-python fits none of the pinned images
    NEEDS_BUILD = "needs_build"  # a package has no wheel: installing it would run its build backend
    PYTEST_CONFIG_CHANGED = "pytest_config_changed"  # pytest config or a conftest.py differs from base
    PYTHON_CONFIG_CHANGED = "python_config_changed"  # pip.conf, uv.toml, .python-version, [tool.uv] changed
    MODULE_STUBBED = "module_stubbed"  # sys.modules[...] = ... or a monkeypatch that replaces a module
    PACKAGE_SHADOWED = "package_shadowed"  # a new __init__.py or module that shadows an installed package
    FOREIGN_ATTRIBUTE_WRITE = "foreign_attribute_write"  # source code writes attributes of an object it did not make
    TEST_RUNNER_PATCHED = "test_runner_patched"  # TestCase, builtins, pytest or a trace hook changed from code
    TEST_HOOK_ADDED = "test_hook_added"  # pytest_* hooks (collection, reporting) added in a file
    PYTHON_UNREADABLE = "python_unreadable"  # a patched .py file too big, too deep or not parseable: a human reads it
    REPO_CONFIG_INVALID = "repo_config_invalid"  # .github/ddra.toml on the base branch cannot be used
    REPO_CONFIG_CHANGED = "repo_config_changed"  # the PR changes ddra.toml, the test script or a file it names
    BUMP_OUTSIDE_TEST_ENV = "bump_outside_test_env"  # a requirements/constraints file the tests do not install
    # Not a gate: a step stopped on the repo or the operator's setup (workflows/error_reasons.py), not on a bug.
    CHECKOUT_REFUSED = "checkout_refused"  # too large, too many files, or paths that differ only in case
    GITHUB_REFUSED = "github_refused"  # a 4xx: the App was uninstalled, or lost a permission
    REPO_MOVED = "repo_moved"  # renamed or transferred: GitHub redirects the old name, which is never followed
    MODEL_REFUSED = "model_refused"  # the key, the credit or the model id (workflows/model_refusal.py): an outage
    SANDBOX_FAILED = "sandbox_failed"  # Docker is up but could not run the container (an image it cannot pull)


@dataclass(frozen=True)
class Finding:
    """One reason a human must look. `path` is the file or lockfile key it is about ("" if none); `lines`, when a
    gate knows them, the 1-based lines of `path` it is about (the proposal warning names them)."""

    code: Reason
    path: str
    detail: str
    lines: tuple[int, ...] = ()
