"""One plain-language next step per run reason code, for the outcome and hand-over comments.

Fixed text written here, never from the model or the repo. A unit test checks that every ending has a line of its
own: each literal reason pr_workflow.py ends a run with, each publisher hand-over, each error ending, every gate
reason code (security.reasons) and every verdict reason (verification.verify). Endings after a proposal edit that
proposal (outcome.py); endings before one get a hand-over comment of their own (handover.py), so they need a line
too.
"""

_NEW_RUN = "push a new commit or reopen the PR to get a new run"

NEXT_STEP: dict[str, str] = {
    # ended after the push, with the PR handed over
    "review_approved": "Nothing more for ddra to do: a human can merge the PR when ready.",
    "auto_merge_enabled": f"Auto-merge is armed on this PR: disable it, then {_NEW_RUN}.",
    "merge_conflict": (
        "The PR has merge conflicts, so GitHub runs no CI on it: resolve them (or have the update bot rebase the PR); "
        "the new head gets a new run."
    ),
    "no_ci": (
        "No CI ran on our commit: check that the repo's workflows run for this PR, "
        "or test the commit yourself before you merge."
    ),
    "ci_failed": "CI failed on our commit: read the failing checks, then fix the PR by hand or revert our commit.",
    "ci_timeout": "CI did not finish within 6 hours on our commit: check the CI runs, then review the PR by hand.",
    "changes_requested": "A reviewer asked for changes: make them by hand on the PR branch.",
    "review_timeout": "Nobody reviewed the PR within 14 days: review it and merge it, or close it.",
    # ended before or during the push
    "approval_timeout": f"Nobody approved the patch within 7 days: {_NEW_RUN}, then approve the new proposal.",
    "approval_withdrawn": f"The approval no longer counted just before the push: {_NEW_RUN}, then approve again.",
    "rejected_by_human": f"A maintainer rejected the patch: fix the PR by hand, or {_NEW_RUN}.",
    "proposal_missing": "The proposal comment was deleted or changed: reopen the PR to get a new run.",
    "too_many_comments": (
        "The PR has 5,000 comments or more, which is more than ddra reads, so it cannot tell whether an approval "
        "still stands: fix the PR by hand."
    ),
    "pr_closed": "The PR was closed: reopen it to get a new run.",
    "pr_not_open": "The PR was not open: reopen it to get a new run.",
    "pr_closed_during_repair": "The PR was closed or merged while ddra worked on it: nothing was proposed or pushed.",
    "head_moved_during_repair": "The PR head moved while ddra worked on it: the new head gets its own run.",
    "fork_pr": "The PR's branch is in a fork, which ddra never works on: fix the PR by hand.",
    "not_a_bump_pr": "The PR's author is not an update bot ddra works for in this repo: fix the PR by hand.",
    "stale_before_push": "The PR head moved before the push: the new head gets its own run and proposal.",
    "branch_moved": "The PR branch moved during the push: the new head gets its own run and proposal.",
    "head_moved": "Someone pushed to the PR after our commit: the new head gets its own run.",
    "head_moved_before_start": "The PR head moved before the run started: the new head gets its own run.",
    "approval_withdrawn_during_publish": (
        "The approval no longer counted while ddra retried an unclear push: check the PR's commits for ours "
        "before anything else, then revert it or approve a new run."
    ),
    "publish_unknown": "ddra could not confirm whether its commit landed: check the PR's commits before anything else.",
    "publish_attempts_exhausted": "GitHub refused the commit several times: apply the proposed patch below by hand.",
    "publish_write_refused": "GitHub refused the commit: apply the proposed patch below by hand.",
    "publish_commit_removed": (
        "ddra's commit landed and was then force-pushed off the branch: ddra will not push it again; apply the "
        "proposed patch by hand if you want it."
    ),
    "publish_reconcile_unavailable": (
        "ddra could not read the branch's push log to rule out a commit of its own: check the PR's commits, then "
        "apply the proposed patch by hand if it is not there."
    ),
    "publish_already_decided": "An earlier attempt already settled this commit: check the PR's commits.",
    # outages and errors
    "github_unavailable": "GitHub stayed unreachable for about half an hour: reopen the PR to get a new run.",
    "model_unavailable": "The model API stayed unavailable for about half an hour: reopen the PR to get a new run.",
    "model_refused": (
        "The model API refused ddra's key, account or model: once the operator has fixed it, reopen the PR to get a "
        "new run."
    ),
    "service_unavailable": "A service stayed unavailable for about half an hour: reopen the PR to get a new run.",
    "database_unavailable": (
        "ddra's database was not reachable during this run: once it is back, reopen the PR to get a new run."
    ),
    "docker_unavailable": (
        "Docker stayed unavailable, or had no free network for the install, for about half an hour: once Docker "
        "runs and has room for networks, reopen the PR to get a new run."
    ),
    # a repo or a setup ddra cannot work with (workflows/error_reasons.py)
    "checkout_refused": (
        "ddra could not unpack the repo: it is too large, has too many files, or has paths that differ only in "
        "case: fix the PR by hand."
    ),
    "github_refused": (
        "GitHub refused a request from ddra (the service's log names it). If the App was uninstalled or lost a "
        "permission, restore it, then reopen the PR to get a new run."
    ),
    "repo_moved": (
        "The repo was renamed or transferred: put its new name in ddra's settings, then reopen the PR to get a new run."
    ),
    "sandbox_failed": (
        "Docker could not run ddra's sandbox (for example, an image could not be pulled): check the service's log, "
        "then reopen the PR to get a new run."
    ),
    "internal_error_after_push": (
        "ddra hit an error after its commit was pushed: review that commit on the PR, then merge or revert it."
    ),
    "internal_error_during_publish": (
        "ddra hit an error while pushing: check the PR's commits, and apply the proposed patch by hand if it is "
        "not there."
    ),
    # runs the drainer ended from outside their workflow (app/drainer.py); the notice workflow posts these
    "workflow_version_retired": "Push a new commit, or close and reopen the PR, to get a new run.",
    "workflow_error": f"ddra's workflow for this run stopped on an error, and this run pushed nothing: {_NEW_RUN}.",
    "workflow_cancelled": f"This run was cancelled, and it pushed nothing: {_NEW_RUN}.",
    "workflow_max_recovery_attempts_exceeded": (
        f"This run kept failing when ddra restarted, so it was stopped, and it pushed nothing: {_NEW_RUN}."
    ),
    "workflow_stalled": (
        "This run stopped making progress: check the PR's commits for one from ddra, then fix the PR by hand, or "
        "push a new commit to get a new run."
    ),
    # literal endings before any proposal (shown in the hand-over comment)
    "no_bump_in_lockfile": "No version bump was found in the lockfile: this PR needs a human.",
    "tests_pass_in_sandbox": "The tests pass in ddra's sandbox: the red CI is likely infrastructure or secrets.",
    "agent_made_no_change": "The repair agent made no change: fix the PR by hand.",
    "daily_cap": (
        "ddra reached a daily spending cap before it had a fix, and it pushed nothing: fix the PR by hand, or once the "
        f"cap has room, {_NEW_RUN}."
    ),
    # the verification verdict (verification.verify), before any proposal
    "check_timed_out": "The tests ran past the time limit in ddra's sandbox: run them yourself and fix the PR by hand.",
    "base_already_red": "The tests already fail on the base branch: fix the base branch first, then reopen the PR.",
    "nothing_to_fix": "The bumped tests pass without a change: the red CI is likely infrastructure or secrets.",
    "no_patch": "The repair agent made no change: fix the PR by hand.",
    "still_failing": "The tests still fail with the agent's change: fix the PR by hand.",
    # patch integrity: the agent weakened the checks instead of fixing the code (security.reasons)
    "test_skip_added": "The change skips or disables tests: fix the PR by hand.",
    "assertions_reduced": "The change removes test assertions: fix the PR by hand.",
    "suppression_added": "The change silences the type checker or linter: fix the PR by hand.",
    "any_type_added": "The change hides a type error with an any-type cast: fix the PR by hand.",
    "empty_catch_added": (
        "The change catches every error and ignores it: check the change below, and apply it by hand if that is "
        "what you want."
    ),
    "test_file_deleted": "The change deletes or empties a test file: fix the PR by hand.",
    "process_exit_added": "The change can end the test process early: fix the PR by hand.",
    "early_return_added": "The change makes a test return before its checks: fix the PR by hand.",
    "trivial_assertion_added": "The change adds assertions that always pass: fix the PR by hand.",
    "assertion_weakened": "The change weakens how tests check results: fix the PR by hand.",
    "expected_value_changed": (
        "The change edits what an existing test expects, not the code it tests: check whether the new value is"
        " right before anything."
    ),
    "egress_added": "The change adds network, process or environment access to the code: read it before anything.",
    "protected_path": "The change touches a file ddra may not edit (a test, CI or config file): fix the PR by hand.",
    "invalid_path": "The change names a file path ddra refuses: fix the PR by hand.",
    # the lockfile and package.json preflight (npm, yarn)
    "lockfile_malformed": "The lockfile cannot be read: regenerate it, then push a new commit.",
    "lockfile_unsupported": "The lockfile format is one ddra does not handle: fix the PR by hand.",
    "non_registry_resolved": "The lockfile resolves a package from outside the registry: review that entry by hand.",
    "install_script": "A package in the lockfile runs an install script: review that package by hand.",
    "missing_integrity": "A lockfile entry has no integrity hash: regenerate the lockfile, then push a new commit.",
    "non_registry_dependency": "package.json names a dependency from outside the registry: review it by hand.",
    "dependency_not_locked": "A dependency is not pinned in the lockfile: regenerate the lockfile, then push again.",
    "yarnclean_changed": "The PR changes .yarnclean, which deletes installed files: review that change by hand.",
    "package_json_malformed": "package.json cannot be read: fix it, then push a new commit.",
    "scripts_changed": "The PR changes the package.json scripts: review that change by hand.",
    "package_manager_changed": "The PR changes the packageManager field: review that change by hand.",
    "engines_changed": "The PR changes the engines field: review that change by hand.",
    "workspace_scan_incomplete": "The repo has too many package.json files for ddra to check: fix the PR by hand.",
    "npmrc_changed": "The PR changes .npmrc, which can redirect installs: review that change by hand.",
    "yarnrc_changed": "The PR changes .yarnrc, which can redirect installs: review that change by hand.",
    # risk rules on the change itself
    "patch_too_large": "The change is larger than ddra proposes: fix the PR by hand.",
    "diff_truncated": "The change is too long to show in full: fix the PR by hand.",
    "long_line": "The change has a very long line that is hard to review: fix the PR by hand.",
    "patch_bytes_too_large": "The change is larger than ddra proposes: fix the PR by hand.",
    "hidden_chars_added": "The change adds invisible or look-alike characters: read it before anything else.",
    "sensitive_package_major": "This is a major bump of a sensitive package: review and test it by hand.",
    "untouched_importer": "Code that uses the bumped package was not checked by the change: review it by hand.",
    "importer_scan_incomplete": "ddra could not find every file that uses the bumped package: review it by hand.",
    "out_of_scope_edit": "The change edits files that do not use the bumped package: read it before anything else.",
    "protected_edit_attempted": "The agent tried to edit a file it may not touch: read the change before anything.",
    # Python projects: preflight and gate findings (security.reasons, the Python section)
    "mixed_ecosystem": "The repo has npm and Python manifests at its root, which ddra does not handle: fix by hand.",
    "project_in_subdirectory": "The Python project is not at the repo root, which ddra does not handle: fix by hand.",
    "no_python_lockfile": "There is no uv.lock or pinned requirements file, so ddra cannot install it: fix by hand.",
    "requirements_unpinned": "A requirement is a range, not an exact pin: pin it with ==, then push a new commit.",
    "requirements_option_refused": (
        "A requirements file uses an option ddra refuses (such as -e or --find-links): review that file by hand."
    ),
    "requirements_encoding": (
        "A requirements file has a BOM, a coding line or bytes that are not UTF-8: save it as plain UTF-8."
    ),
    "unsupported_python": "The project's requires-python fits none of ddra's Python images: fix the PR by hand.",
    "needs_build": "A package has no wheel and would need building from source: install and test it by hand.",
    "metadata_write_failed": (
        "The packages installed, but ddra could not write the project's own name and version for the tests: "
        "reopen the PR to get a new run, or fix the PR by hand."
    ),
    "pytest_config_changed": "The PR changes the pytest config or a conftest.py: review that change by hand.",
    "python_config_changed": "The PR changes pip, uv or Python version settings: review that change by hand.",
    "module_stubbed": "The patch replaces a module the tests use with a stub: fix the PR by hand.",
    "package_shadowed": "The patch adds a module named like an installed package: fix the PR by hand.",
    "foreign_attribute_write": (
        "The patch changes an object from a library or the test runner: read that change before anything else."
    ),
    "test_runner_patched": "The patch changes the test runner from code: fix the PR by hand.",
    "test_hook_added": "The patch adds a pytest or unittest hook: read that change before anything else.",
    "python_unreadable": "A patched Python file is too big, too deep or does not parse: read it by hand.",
    "repo_config_invalid": "The repo's .github/ddra.toml cannot be used: fix it on the base branch, then reopen.",
    "repo_config_changed": "The PR changes .github/ddra.toml or the test script it names: review that change by hand.",
    "bump_outside_test_env": "The PR bumps a pin file the tests never install: test that bump by hand.",
    # Python projects: the per-test outcome check and the runtime runner check (verification.outcomes)
    "test_report_missing": "A test run left no per-test report (it may have ended itself early): fix the PR by hand.",
    "test_runner_tampered": "The test runner was changed while the tests ran: read the patch before anything else.",
    "test_outcome_regressed": "A test that passed before the bump no longer passes: fix the PR by hand.",
    "target_test_not_passing": "A test the bump broke still does not pass (or is skipped): fix the PR by hand.",
    "test_count_reduced": "Fewer tests ran than on the base branch: check what stopped running, then fix by hand.",
    "test_removed_declared": (
        "The agent removed tests on purpose and gave a reason: check each removal and that reason, then fix by hand."
    ),
}

_PREFIXED = (
    ("internal_error:", f"ddra hit an error and pushed nothing: {_NEW_RUN}."),
    ("agent_", "The repair agent stopped without a fix: fix the PR by hand."),
)

FALLBACK = "Check the run's reason above, then fix the PR by hand."


def next_step(reason: str) -> str:
    if reason in NEXT_STEP:
        return NEXT_STEP[reason]
    return next((line for prefix, line in _PREFIXED if reason.startswith(prefix)), FALLBACK)
