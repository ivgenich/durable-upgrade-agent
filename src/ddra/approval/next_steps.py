"""One plain-language next step per run reason code, for the outcome comment.

Fixed text written here, never from the model or the repo. A unit test checks that every outcome comment has a
line of its own: each literal reason pr_workflow.py ends a run with, each publisher hand-over, and each error ending.
The reasons a run can end with before it posts a proposal get no outcome comment at all (no comment to edit): the
preflight findings, `agent_<outcome>`, and the verification verdict's reasons (`check_timed_out`,
`base_already_red`, `nothing_to_fix`, `no_patch`, `still_failing` and the gate findings). Those that would reach
`next_step` anyway get a prefix line or FALLBACK.
"""

_NEW_RUN = "push a new commit or reopen the PR to get a new run"

NEXT_STEP: dict[str, str] = {
    # ended after the push, with the PR handed over
    "review_approved": "Nothing more for ddra to do: a human can merge the PR when ready.",
    "auto_merge_enabled": f"Auto-merge is armed on this PR: disable it, then {_NEW_RUN}.",
    "merge_conflict": (
        "The PR has merge conflicts, so GitHub runs no CI on it: resolve them (or have Dependabot rebase the PR); "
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
    "rejected_by_human": f"A maintainer rejected the patch: fix the PR by hand, or {_NEW_RUN}.",
    "proposal_missing": "The proposal comment was deleted or changed: reopen the PR to get a new run.",
    "pr_closed": "The PR was closed: reopen it to get a new run.",
    "pr_not_open": "The PR was not open: reopen it to get a new run.",
    "stale_before_push": "The PR head moved before the push: the new head gets its own run and proposal.",
    "branch_moved": "The PR branch moved during the push: the new head gets its own run and proposal.",
    "head_moved": "Someone pushed to the PR after our commit: the new head gets its own run.",
    "head_moved_before_start": "The PR head moved before the run started: the new head gets its own run.",
    "publish_unknown": "ddra could not confirm whether its commit landed: check the PR's commits before anything else.",
    "publish_attempts_exhausted": "GitHub refused the commit several times: apply the proposed patch below by hand.",
    "publish_write_refused": "GitHub refused the commit: apply the proposed patch below by hand.",
    "publish_already_decided": "An earlier attempt already settled this commit: check the PR's commits.",
    # outages and errors
    "github_unavailable": "GitHub stayed unreachable for about half an hour: reopen the PR to get a new run.",
    "model_unavailable": "The model API stayed unavailable for about half an hour: reopen the PR to get a new run.",
    "service_unavailable": "A service stayed unavailable for about half an hour: reopen the PR to get a new run.",
    "docker_unavailable": (
        "Docker stayed unavailable for about half an hour: start Docker, then reopen the PR to get a new run."
    ),
    "internal_error_after_push": (
        "ddra hit an error after its commit was pushed: review that commit on the PR, then merge or revert it."
    ),
    "internal_error_during_publish": (
        "ddra hit an error while pushing: check the PR's commits, and apply the proposed patch by hand if it is "
        "not there."
    ),
    # literal endings before any proposal (no outcome comment then; listed so the source scan finds no gap)
    "no_bump_in_lockfile": "No version bump was found in the lockfile: this PR needs a human.",
    "tests_pass_in_sandbox": "The tests pass in ddra's sandbox: the red CI is likely infrastructure or secrets.",
    "agent_made_no_change": "The repair agent made no change: fix the PR by hand.",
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
