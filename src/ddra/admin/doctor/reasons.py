"""Every reason at the scanned sites of the service for giving a repo no run, and the doctor line that covers it.

Keys are the reason strings as the service writes them; an f-string's (or a log line's %-) fields are written `{}`.
A test (tests/unit/admin/test_doctor_reasons.py) reads every reason at the scanned sites of the service's source
and fails when one has no entry here, or when it meets an expression there it cannot read.

HOST: the reason is about the host, not the repo; doctor leaves it to the start-up refusals, GET /healthz and
ddra-alert.

Not here: findings about a PR's patch or its diff (install scripts, a changed .npmrc, an unpinned requirement in
the head...). Those come after a run starts, and the run hands them to a person with a comment.
"""

from dataclasses import dataclass

HOST = "host"


@dataclass(frozen=True)
class Entry:
    check: str  # the doctor check id (a Line.check), or HOST
    source: str  # where the service emits it
    meaning: str


def _e(check: str, source: str, meaning: str) -> Entry:
    return Entry(check, source, meaning)


_ROUTER = "github/event_router.py"
_INBOX = "storage/inbox_processor.py"
_REOPEN = "storage/reopen_guard.py"
_ADMIT = "storage/admission.py"
_DRAIN = "app/drainer.py"
_BUDGET = "agent/budget.py"
_RUNTIME = "workflows/runtime.py"
_WORKFLOW = "workflows/pr_workflow.py"
_PREFLIGHT = "workflows/checkout_steps.py"
_LAYOUT = "ecosystems/python/layout.py"
_KIND = "security/lockfile_kind.py"
_ROUND = "workflows/repair_round.py"
_POLL = "app/poller.py"
_HOOK = "app/webhooks.py"

REASONS: dict[str, Entry] = {
    # Webhook routing: what a delivery means.
    "our own status check": _e("events", _ROUTER, "the status check's own webhook; it is not CI"),
    "event {}": _e("events", _ROUTER, "an event the service does not route"),
    "comment on an issue, not a PR": _e("events", _ROUTER, "a comment wakes only a PR's run"),
    "pull_request.{}": _e("bump_prs", _ROUTER, "a PR action that starts no run (only opened, synchronize, reopened)"),
    "author {} is not an update bot": _e(
        "bump_prs", _ROUTER, "only PRs by Dependabot, Renovate and the repo's extra_update_bots get runs"
    ),
    "author {} is not a bot account": _e("bump_prs", _ROUTER, "the login matches, but GitHub's user type is not Bot"),
    "head branch is in a fork": _e("bump_prs", _ROUTER, "a PR whose head branch is in a fork"),
    "not_a_bump_pr": _e("bump_prs", _ROUTER, "the run's PR is not an update bot's"),
    "fork_pr": _e("bump_prs", _ROUTER, "the run's PR head is in a fork"),
    # The inbox and the allowlist.
    "ignore_not_allowed": _e("allowlist", _INBOX, "a run-starting delivery for an unlisted repo"),
    "reopen_refused": _e("queue", _REOPEN, "a reopen refused (audit event)"),
    "this head already had {} runs (limit {})": _e("queue", _REOPEN, "at most 3 runs per head"),
    "the reopen is not newer than this head's last run (a replayed or late delivery)": _e(
        "queue", _REOPEN, "a replayed or late reopen"
    ),
    # Admission: waiting and parked runs.
    "waiting_unlisted": _e("allowlist", _ADMIT, "a waiting run parked: its repo is off the list"),
    "waiting_again": _e("allowlist", _ADMIT, "a never-started run parked again: its repo is off the list"),
    "repo_not_allowed": _e("allowlist", _ADMIT, "why a run was put back to waiting"),
    "waiting_capped": _e("caps", _ADMIT, "a waiting run held: a daily cap has no room for a model call"),
    # The drainer ends runs whose workflow cannot go on: the host's trouble, not the repo's.
    "workflow_error": _e(HOST, _DRAIN, "the run's workflow failed"),
    "workflow_cancelled": _e(HOST, _DRAIN, "the run's workflow was cancelled"),
    # also set by the run itself when its repair round passed the limit (workflows/pr_workflow.py)
    "workflow_max_recovery_attempts_exceeded": _e(HOST, _DRAIN, "the workflow crashed too often"),
    "workflow_version_retired": _e(HOST, _DRAIN, "started by a retired version, nothing runs it"),
    "workflow_stalled": _e(HOST, _DRAIN, "no step for 8 days"),
    # Budgets: per run, and the daily caps (all runs, the account, the repo).
    "LLM call limit {} reached": _e("caps", _BUDGET, "DDRA_MAX_LLM_CALLS per run"),
    "next call could pass ${} (spent ${})": _e("caps", _BUDGET, "DDRA_BUDGET_USD_PER_RUN"),
    "tool call limit {} reached": _e("caps", _BUDGET, "DDRA_MAX_TOOL_CALLS per run"),
    "next call could pass {}": _e("caps", _ROUND, "a daily cap, read again at the call, has no room"),
    "next call could pass the ${} spend cap of {} in 24 hours": _e("caps", _ROUND, "a daily cap has no room"),
    "no price for model {}: stopped before spending more": _e("model", _ROUND, "the price table lacks the model"),
    "cap:all": _e("caps", _RUNTIME, "DDRA_BUDGET_USD_PER_DAY over all runs"),
    "cap:account": _e("caps", _RUNTIME, "the account's daily cap in the settings file"),
    "cap:repo": _e("caps", _RUNTIME, "the repo's daily cap in the settings file"),
    # Poll mode (and the webhook catch-up): a repo or a PR skipped for one pass.
    "poll {}: rate limited, backing off {}s": _e(HOST, _POLL, "the App's GitHub rate limit"),
    "poll {}: {}; trying again next pass": _e("repo_access", _POLL, "GitHub refused or failed a list of the repo"),
    "poll {}: unexpected error again ({}); skipping this repo for this pass": _e(
        HOST, _POLL, "a GitHub answer the code did not expect, or a bug; the first pass logged the traceback"
    ),
    "poll {}#{}: {}; skipping this PR for this pass": _e("bump_prs", _POLL, "one PR's lists failed"),
    # The webhook endpoint: a delivery refused before it is stored. The webhook secret and the proxy are the host's.
    "bad signature": _e(HOST, _HOOK, "DDRA_WEBHOOK_SECRET differs from the App's"),
    "bad content-length": _e(HOST, _HOOK, "a malformed delivery"),
    "payload too large": _e(HOST, _HOOK, "a delivery over the size limit"),
    "body is not JSON": _e(HOST, _HOOK, "a malformed delivery"),
    "body is not a JSON object": _e(HOST, _HOOK, "a malformed delivery"),
    # The run's own steps before any repair.
    "pr_not_open": _e("bump_prs", _WORKFLOW, "the PR closed before the run started"),
    "head_moved_before_start": _e("bump_prs", _WORKFLOW, "the bot pushed again before the run started"),
    "no_bump_in_lockfile": _e("lockfile", _WORKFLOW, "the PR changes no lockfile entry"),
    "no_npm_lockfile": _e("lockfile", _PREFLIGHT, "no lockfile the service reads"),
    # The repo's layout (Python) and lockfile kind (npm, yarn v1), read from the tree.
    "lockfile_unsupported": _e("lockfile", _LAYOUT, "poetry, pipenv or pdm"),
    "mixed_ecosystem": _e("lockfile", _LAYOUT, "npm and Python at the root"),
    "no_python_lockfile": _e("lockfile", _LAYOUT, "no uv.lock and no pinned requirements"),
    "non_registry_resolved": _e("lockfile", _LAYOUT, "uv.lock resolves from outside the registry"),
    "project_in_subdirectory": _e("lockfile", _LAYOUT, "the project is not at the repo root"),
    "repo_config_invalid": _e("lockfile", _LAYOUT, ".github/ddra.toml cannot be used"),
    "requirements_encoding": _e("lockfile", _LAYOUT, "a requirements file with a BOM or not UTF-8"),
    "requirements_option_refused": _e("lockfile", _LAYOUT, "-e, --find-links and the like"),
    "requirements_unpinned": _e("lockfile", _LAYOUT, "a requirement that is a range"),
    "unsupported_python": _e("lockfile", _LAYOUT, "requires-python fits no pinned image"),
    "{}: not a regular file": _e("lockfile", _KIND, "a lockfile that is a link or a folder"),
    "{} present: pnpm projects are not supported": _e("lockfile", _KIND, "pnpm"),
    "both {} and {}: unclear which one the install reads": _e("lockfile", _KIND, "npm and yarn lockfiles"),
    "{} is a Yarn Berry (v2+) lockfile: only yarn v1 is supported": _e("lockfile", _KIND, "Yarn Berry"),
    "{} has no '# yarn lockfile v1' header": _e("lockfile", _KIND, "a yarn.lock of unknown format"),
}
