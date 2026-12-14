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
