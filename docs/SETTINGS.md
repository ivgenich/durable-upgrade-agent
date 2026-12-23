# Per-repository settings

The service works only on repositories you list. For each one you can set a push policy, a daily budget, who may
approve and which update bots it takes besides Dependabot and Renovate. For each GitHub account the App is installed on (by the account's numeric id) you can set a daily budget
too. The code is in
`src/ddra/core/repo_settings.py` (the rules) and `src/ddra/core/repo_settings_file.py` (loading the file).

## Where the settings come from

Set one of these two, not both:

- `DDRA_REPO_SETTINGS`: the path of a TOML file, described below. Use it when you want per-repo or
  per-account settings.
- `DDRA_REPOS`: a comma list of `owner/name`. Every listed repo uses `DDRA_PUSH_POLICY` and only the service-wide
  daily cap. This is how the service worked before the settings file. Case does not matter here either: a repo
  listed twice in different case (`acme/widget,Acme/Widget`) counts once.

`ddra-serve` refuses to start when both are empty, or both are set, or `DDRA_BUDGET_USD_PER_DAY` is not set (see
Budgets). It reads the list once, at start. To change it,
edit the file and restart the service.

## A repository that is not listed

It is ignored. A delivery that would start a run for it starts nothing. The inbox marks it processed with the
action `ignore_not_allowed`, and the log says why. This holds in webhook mode and in poll mode: both go through the
same inbox processor (`src/ddra/storage/inbox_processor.py`). Poll mode and the webhook catch-up list only the listed
repos.

A run that already exists keeps going when its repo leaves the list, but it can no longer be approved: nobody is
an approver for a repo that is not listed. It still gets wake-ups, a new head on its PR included, so it can read
a reject, see that it is superseded, time out or end some other way. A run that was recorded but whose workflow
never started (a crash between the two) is not started while its repo is off the list: only the drainer's resume
pass starts such a run, never a wake. No new run starts for the repo from any path: a webhook, the poller, the webhook catch-up, or a
successor run for a new head on the same PR (`create_successor` in `src/ddra/workflows/run_steps.py`). A successor
refused this way is settled for good: it does not come back when the repo is listed again. A later push to the PR
starts a run as usual.

In poll mode the poller lists only the listed repos. A run of a repo taken off the list reads GitHub only on its
own timer (every 900 seconds while it waits), so a reject there is seen up to 15 minutes later. In webhook mode
the comment's webhook still wakes it at once.

Why ignore rather than propose with the global cap: an App can be installed on "All repositories". A repo you did
not name would then get paid model calls and a proposal comment from the bot. Ignoring it spends nothing and
writes nothing. You add a repo by naming it.

`ddra-live` reads the same list or file, with the same checks. It refuses a repo that is not listed, before any
GitHub call or model call, and it does not start when neither `DDRA_REPOS` nor `DDRA_REPO_SETTINGS` is set. A listed
repo gets its push policy, its approvers and its daily cap, and the run's account gets its daily cap, as under
`ddra-serve`. Before 0.3.0 it read neither: any writer could approve, and only the run's cap and
`DDRA_BUDGET_USD_PER_DAY` applied. A run that an older `ddra-live` started and a new one resumes may replay steps
it had already recorded: a pre-push approval check made with no approver list, and a round with no account (so no
account cap for that round). The per-run cap still bounds it. Finish such runs before you upgrade.

## The model fallback is one setting for the service

`DDRA_MODEL_FALLBACK` (default `true`) lets the Anthropic API answer with another of its models when `DDRA_MODEL` declines
a call. It uses a beta of the API (`server-side-fallback-2026-07-01`). Set it to `false` when your policy forbids a beta or
a second model. It is an environment setting for every listed repo, not a key of this file. What changes:
[OPERATIONS.md](OPERATIONS.md#the-model-its-price-and-the-fallback).

## The status check is one setting for the service

`DDRA_STATUS_CHECK=true` shows each run's state as a check on its PR, for every listed repo. It is an environment
setting, not a key of this file. It needs an extra App permission and is off by default
([OPERATIONS.md](OPERATIONS.md#the-status-check)). When a repo leaves the list, the open checks of its runs are closed
as `neutral`, and its runs get no new one.

## Signed approval records are one setting for the service

`DDRA_ATTEST_KEY_PATH` names the private key file that signs a record of each approved push, for every listed repo. It is an
environment setting, not a key of this file. Blank is off. The file must be an Ed25519 key that only the service's user can
read; a bad one stops the start. In the compose stack, `DDRA_ATTEST_KEY_FILE` in `compose.env` says which file of the host is
mounted; alone it turns nothing on. See [ATTESTATION.md](ATTESTATION.md).

## The file

```toml
version = 1                      # required; the only layout so far

[accounts.4242]                  # the account's id: `gh api users/acme --jq .id` (an organization too)
login = "acme"                   # optional: a label for people; nothing reads it
daily_budget_usd = 5.0           # optional: all runs of repos this account's installation holds, last 24 hours

[repos."acme/widget"]
push_policy = "approve_first"    # optional: approve_first (the default) or auto
daily_budget_usd = 2.0           # optional: this repo's runs, last 24 hours
approvers = [                    # optional: only these users may approve; without it, any writer
  { login = "wanda", id = 583231 },   # id: `gh api users/wanda --jq .id`
  { login = "ops-user", id = 9001234 },
]
extra_update_bots = ["acme-updates[bot]"]   # optional: bots taken besides Dependabot and Renovate

[repos."acme/docs"]              # listed with no settings: approve_first, no repo cap
```

Rules, each checked at start:

- `version` must be `1`. `repos` must list at least one repo.
- Unknown keys are refused, at every level. A typo such as `daily_budget = 2` stops the start; it never loosens a
  limit by being ignored.
- Values must have the right type: a budget is a number above 0 and finite (`"2.0"` in quotes is refused).
  `push_policy` is `approve_first` or `auto`.
- Repo names are `owner/name`. Accounts are keyed by their numeric id, not by their login.
- GitHub names ignore case, so `acme/Widget` and `ACME/widget` are the same repo. Listing both is refused. The same
  holds for approver logins. A repo listed in another case than GitHub's is served: polls, the webhook catch-up and
  `ddra-live` read GitHub's spelling and use it, as webhooks do. An approver id listed twice is refused too.
- `approvers` holds at least one user, each with a `login` and its numeric `id`. A bot login (ending in `[bot]`) is
  refused there: a bot never approves.
- `extra_update_bots` holds at least one login, each ending in `[bot]` (in lower case) with only letters, digits,
  `-` and `_` before it. An empty entry, white space, any other character, a login listed twice (case ignored),
  `dependabot[bot]` or `renovate[bot]` (always taken), and this service's own App are refused.

Access, also checked at start:

- It must be a regular file of at most 1 MiB, and not a symbolic link. It is opened once without following a link,
  and the checks read that open file, so it cannot be swapped between the check and the read.
- The file and every folder above it, up to `/`, must be owned by root or by the user named in
  `DDRA_REPO_SETTINGS_OWNER` (a user name or uid), and none of them may be writable by group or others. This is the
  rule OpenSSH's StrictModes uses: whoever can write a folder on the way can replace what is below it. One
  exception: a folder owned by root with the sticky bit, such as `/tmp`, where only an entry's owner or root can rename
  or replace it. The folder below it is still checked. A file system that ignores the sticky bit (some network
  mounts) would break this, so keep the file on a local disk. Two sets of
  folders are checked: those of the path as written, each read without following a link (a link is checked by its
  owner only, since a link's own mode means nothing), and those of the path with every link resolved. On macOS
  `/etc` is a link to `/private/etc`, so `/private` and `/private/etc` are checked too.
- None of them may be owned by the service's own user, even when `DDRA_REPO_SETTINGS_OWNER` names it. That user
  could rename the file or its folder and put its own in place. So the service must not run as root either.
- The service's own user must not be able to write the file or its own folder (an ACL, say). Only these two are
  checked for ACLs; the folders higher up are checked by owner and mode alone.

Otherwise a compromised service could raise its own caps or add repos, and they would hold after the next restart.

The one override is `DDRA_REPO_SETTINGS_SELF_OWNED=true`, for one Mac where the service runs as your own user. It
accepts a file and folders that user owns and can write. It logs a warning at every start, and the metric
`ddra_repo_settings_self_owned` is 1. Do not set it on a server.

## What the file protects against

The service holds the GitHub App key. A service that is fully taken over can push, comment and spend with that key
no matter what the file says. The root-owned file guards against something smaller: a change to the service's
settings by someone who can write as the service's user (its working folder, its home, its database) but cannot
run code as it, and against a partial compromise outliving a restart. The Linux units and the compose file set
`DDRA_ENV_FILES=none`, so the service reads its settings only from the environment the unit or compose sets
(`/etc/ddra/*.env`); a `.env` in its working folder or a `~/.config/ddra/ddra.env` in its home is ignored, since the service's user owns both (`src/ddra/core/config.py`).
Run `ddra-admin` the same way (`systemd-run -p Environment=DDRA_ENV_FILES=none`, [LINUX.md](LINUX.md)).

On a Linux server, make it root's and readable by the service:

```sh
sudo install -o root -g ddra -m 0640 repos.toml /etc/ddra/repos.toml
# in /etc/ddra/ddra.env: DDRA_REPO_SETTINGS=/etc/ddra/repos.toml (and DDRA_REPOS empty)
```

On one Mac, put the file in `~/.config/ddra/` (mode 0600 or 0644) and set `DDRA_REPO_SETTINGS_SELF_OWNED=true`.

## Push policy

A repo's `push_policy` can only narrow the service's. `auto` holds for a repo only when `DDRA_PUSH_POLICY=auto` too.
`auto` is turned off for every ecosystem today, so every run waits for an approval either way
([THREAT_MODEL.md](THREAT_MODEL.md#auto-is-off)). The run records its policy once (`policy_step`). With
`DDRA_AUTO_RULE` off (the default), editing the file and restarting does not change the route of a run in
progress. With `DDRA_AUTO_RULE=pristine_canary` and `DDRA_PUSH_POLICY=auto`, a repo's `push_policy` also decides
whether the rule's checks run, read in workflow code (`src/ddra/workflows/auto_route.py`). Changing it while a run of
that repo is in flight can stop the resumed run with a replay error: it ends `workflow_error` and pushes nothing.
Taking the repo off the list has the same effect. Change either with no run of the repo in flight.

## Approvers

Without `approvers`, any human with write, maintain or admin access may approve, as before. With it, an approval
counts only from a listed user that also has write access now. Users are matched by their numeric GitHub id, not by
login: if a listed user renames their account and someone else takes the old login, that account does not pass. A reject (`/ddra reject`, or a review asking for
changes) still counts from any writer: it only stops a push.

The list applies to the approval comment and to the PR review. GitHub teams are not supported: reading team
members needs an App permission ddra does not ask for. List the people instead.

A machine user is a plain GitHub account (type User) that a team uses for automation. ddra cannot tell it from a
person. Without a list it approves like any writer. If that is not what you want, set `approvers` and leave it out.
Accounts GitHub marks as bots never approve.

An approval comment that was edited or hidden after it was posted never counts, with or without a list. Any writer
can edit another user's comment, and GitHub's REST API does not say who made the edit, so an edited approval could
be someone else's words under an approver's name. The check compares the comment's `updated_at` with its
`created_at`. Hiding (minimizing) a comment moves `updated_at` too, so a hidden approval is refused as well; that
fails safe. Post a new comment to approve. An edited `/ddra reject` still counts: it only stops a push.

One known gap: an edit within the same second as the post keeps the two times equal and is not caught. GitHub's
GraphQL API (`lastEditedAt`, `editor`) would close it; reading it would add a second API to every check.

The approval and the approver's access are read again right before the push, and again before every retry of an
unclear push (since workflow version `ddra-11`). If that read shows a reject, or an approval that no longer counts,
the run stops retrying and ends `NEEDS_HUMAN approval_withdrawn_during_publish`. The earlier write may have landed,
so check the PR's commits. If GitHub does not answer that read, the retries go on as before: a write that may have
landed is still reconciled, for up to 24 hours, then the run ends `publish_unknown`.

One gap: the read is a recorded step. If the service stops between that read and the push, the run replays the
recorded "approved" on restart and pushes. A `/ddra reject` posted while it was down is not seen for that push.
The same holds for a bot, an approver or a repo taken off the list in that restart.
The pushed bytes and head are still the approved ones ([THREAT_MODEL.md](THREAT_MODEL.md), T17).

## Update bots

The service works only on pull requests opened by an update bot, from a branch in the repo itself. Dependabot and
Renovate are always taken. `extra_update_bots` adds other bots for one repo, for example a self-hosted Renovate that
runs under your own GitHub App. It cannot remove the two. With `DDRA_REPOS` there is no such list: use the file.

- **Only this file counts.** A list in a file of the repository or of a pull request is never read.
- **Two things must match**: the author's login, ignoring case as GitHub does, and GitHub's user type, which must be
  `Bot`. A person's account has the type `User`, so it does not pass whatever its login. A payload with no type is
  refused.
- **One rule for every path** (`author_refusal` in `src/ddra/github/event_router.py`): webhooks, polls, the webhook
  catch-up, `ddra-live`, `ddra-admin runs retry`, a successor run, and each run again when it loads its PR.
- **The login** is the App's slug plus `[bot]`. Read it from a PR the bot opened:
  `gh api repos/acme/widget/pulls/12 --jq '.user.login, .user.type'`.
- The rest does not depend on the bot. The bump is read from the changed lockfile, not from the PR's title, branch
  name or commit author. A PR that changes no lockfile entry ends `NEEDS_HUMAN no_bump_in_lockfile`.

List only a bot whose pull requests you would let run in the sandbox and spend model budget. A shared login is as
open as the people who can use it: `github-actions[bot]` is the author of every PR that any workflow of the repo opens
with its `GITHUB_TOKEN`. Prefer an App of its own for the update bot.

The service's own App is refused in the list. ddra opens no pull requests, and it knows the commits it pushed, so
such an entry could not start a loop; it would only be a mistake.

**Taking a bot off the list** (edit the file, restart) works like taking a repo off:

- no new run starts for its PRs from any path; a successor refused this way is settled for good;
- a run already repairing carries on. It can spend up to its per-run cap and post a proposal that nobody can approve;
  `/ddra reject` or closing the PR ends it;
- a proposal that waits can no longer be approved, and an approval already given no longer counts: the PR's author is
  checked again right before the push, and the run ends `NEEDS_HUMAN not_a_bump_pr`. One gap: a service stopped
  between that check and the push replays the check it recorded ([Approvers](#approvers), "One gap").
  With the off-by-default auto rule on, retries of an unclear push do not check the author again;
- in webhook mode a push to the PR, or its closing, still wakes the run in progress, so it can end. In poll mode a
  closing wakes it at the next poll; a push is seen on the run's own timer, up to 15 minutes later.

Two differences. A run that has not started yet is not parked: when its turn comes it loads the PR and ends
`NEEDS_HUMAN not_a_bump_pr`, with no download and no model call. And after our commit is pushed, a review of it still
decides how the run ends (`review_approved`); for a repo off the list no review counts. Nothing more is pushed in
either case.

`ddra-admin doctor owner/repo` names the open PRs ignored because of their author when that author is a bot.

## Budgets

Every model call must fit every cap that applies to it, before the call:

| Cap | Set by | Counts |
|---|---|---|
| The run's cap | `DDRA_BUDGET_USD_PER_RUN` (default $2) | this run |
| All runs | `DDRA_BUDGET_USD_PER_DAY` (required by `ddra-serve`) | every run, last 24 hours |
| The account | `[accounts.<id>] daily_budget_usd` | the runs recorded for that account, last 24 hours |
| The repo | `[repos."<owner/name>"] daily_budget_usd` | that repo's runs, last 24 hours |

`ddra-serve` refuses to start without `DDRA_BUDGET_USD_PER_DAY`. There is no default amount: only the operator knows
what a day may cost. There is no monthly cap: a daily cap bounds a month too (30 times the day), and a second window
would add a query under the same lock for little gain.

A budget in the file never raises another cap. One account's spend never counts against another's cap.

A run's account is the GitHub user or organization whose App installation holds its repo when its repair begins.
GitHub names it in the same lookup that finds the installation for the token
(`GET /repos/<owner>/<name>/installation`, its `account.id`). It is recorded on the run (`repair_runs.account_id`),
once, and never changed. So a repo that is renamed, or moved to another account, never moves spend already made
into another account's scope; its new runs count under the account it has then. A lookup with no account id stops
the round: it would not know whose cap it spends.

Why the account id and not the installation id: if the App is uninstalled and installed again, GitHub gives the
installation a new id, but the account keeps its id. Keyed by the installation, a reinstall would start a fresh
cap with no spend, and what the old id spent in the last 24 hours would not count. Keyed by the account, it does.
The id and not the login: a renamed account keeps its id, and a login given up can be taken by someone else. An
App can be installed once per account, so an account's cap covers what one installation would.

The service asks GitHub for a repo's installation again each time the repo's token is renewed (hourly), and again
at once when a token request is refused. A request that GitHub answers 401 (the old installation's token was
revoked) drops the repo's token and its installation. The same request is then sent once more, with a token
minted from the installation GitHub names now; a second 401 is an error. A
reinstall needs no restart (`src/ddra/github/app_auth.py`, `src/ddra/github/app_clients.py`).

After migration 0002, runs that started before it have no account recorded. Their spend counts toward the
service-wide cap and their repo's cap, but not toward any account's cap, for the 24 hours it stays in the window.

Each cap counts what the daily cap has always counted, limited to its runs: usage rows, calls in flight and calls killed
before their usage row at their worst case, and open reservations (`src/ddra/storage/spend_scope.py`). The checks and
the reservation run under one Postgres advisory lock, so parallel runs cannot both take the last room.

The caps are read again by every attempt of a paid call, a replay after a crash included
(`src/ddra/storage/replay_check.py`). A process killed after each call and before its usage row stops paying once
the counted calls reach a cap. The round then ends over budget. See [ARCHITECTURE.md](ARCHITECTURE.md), the budget
section.

A new run waits while one of its daily caps has no room for a whole run (2.5 times what one model call reserves), and starts by itself when there is room. A
cap smaller than one call can cost never has room: runs under it end `daily_cap`, and `ddra-serve` logs an error at its
start. The least a cap can usefully be depends on the model; `ddra-admin doctor` prints the amount when a cap is too small
([OPERATIONS.md](OPERATIONS.md#load-limits)).

Budgets are read when the service starts. A change applies to calls after the restart, also inside runs already
in progress, because each call reads the caps again.

## Fairness between installations

Spend is kept apart; time is not. The service runs `DDRA_MAX_CONCURRENT_CHECKS` checks at once (default 1). Every
run waits for a free slot, in no set order, so one installation with many open PRs can keep another waiting. Its
account's daily cap bounds how much it can spend, not how long others wait. With more than one tenant, raise the
slot count if the host has the memory, or give a busy tenant its own service. A per-installation slot or a
round-robin queue is not built. Runs also wait to start: at most `DDRA_MAX_ACTIVE_RUNS` do work at once (default 5
per check slot), and the rest start in the order they arrived, whatever their repo or account. Installs have their
own limit, `DDRA_MAX_CONCURRENT_INSTALLS` (default 4). Successor runs and `ddra-live` runs are not held back by the
run limit ([OPERATIONS.md](OPERATIONS.md#load-limits)). A run that has waited to start for more than
`DDRA_ALERT_WAITING_H` hours (default 6) is an alert, and `ddra-mac report` shows the oldest waiting run.
A repo or an account at its daily cap does not hold up the others: its runs wait and take no place.

## Credentials

Each repo's GitHub client asks GitHub which installation the repo belongs to, and gets a token from that
installation scoped to that one repo (`src/ddra/github/app_auth.py`, `src/ddra/github/app_clients.py`). The token
cache is keyed by repo. A repo's client never carries another repo's token. Checked in
`tests/unit/test_installation_isolation.py`.

## Where to check

- Validation and the unlisted default: `tests/unit/test_repo_settings.py`, `tests/unit/test_runtime_repo_policy.py`.
- The allowlist in the inbox and for successor runs: `tests/integration/test_inbox_allowlist.py`,
  `tests/app/test_service.py`, `tests/integration/test_successor_settling.py`.
- File ownership, folders up to `/`, symbolic links and the Mac override: `tests/unit/test_repo_settings.py`; env
  files off with `DDRA_ENV_FILES=none`: `tests/unit/test_config.py`; the metric: `tests/app/test_ops_endpoints.py`.
- A reinstalled App (a new installation, the same account): `tests/unit/test_installation_isolation.py`,
  `tests/integration/test_spend_scopes.py`.
- Caps per account and repo, and a moved repo: `tests/integration/test_spend_scopes.py`.
- Update bots: the list and the author rule on each path, `tests/unit/test_update_bots.py`; through the built service,
  successor runs and a bot taken off the list, `tests/integration/test_update_bots.py`; approvals after that,
  `tests/unit/approval/test_removed_bot.py`.
- Approvers by user id, edited approvals, a repo taken off the list, machine users, and the re-check before each
  publish retry (an outage included): `tests/unit/approval/test_approver_roles.py`,
  `tests/unit/test_pr_workflow_paths.py`.
- The caps on replay: `tests/integration/test_replay_cap.py` (in process) and `tests/faults/test_crash_loop.py` (real
  kills and DBOS recovery).
