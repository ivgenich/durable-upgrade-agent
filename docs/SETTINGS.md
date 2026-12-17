# Per-repository settings

The service works only on repositories you list. For each one you can set a push policy, a daily budget and who may
approve. For each installation of the GitHub App (by its numeric id) you can set a daily budget too. The code is in
`src/ddra/core/repo_settings.py` (the rules) and `src/ddra/core/repo_settings_file.py` (loading the file).

## Where the settings come from

Set one of these two, not both:

- `DDRA_REPO_SETTINGS`: the path of a TOML file, described below. Use it when you want per-repo or
  per-installation settings.
- `DDRA_REPOS`: a comma list of `owner/name`. Every listed repo uses `DDRA_PUSH_POLICY` and only the service-wide
  daily cap. This is how the service worked before the settings file.

`ddra-serve` refuses to start when both are empty, or both are set, or `DDRA_BUDGET_USD_PER_DAY` is not set (see
Budgets). It reads the list once, at start. To change it,
edit the file and restart the service.

## A repository that is not listed

It is ignored. A delivery that would start a run for it starts nothing. The inbox marks it processed with the
action `ignore_not_allowed`, and the log says why. This holds in webhook mode and in poll mode: both go through the
same inbox processor (`src/ddra/storage/inbox_processor.py`). Poll mode and the webhook catch-up list only the listed
repos.

A run that already exists keeps going when its repo leaves the list. It still gets wake-ups, so it can read an
approval or end. Only new runs are refused.

Why ignore rather than propose with the global cap: an App can be installed on "All repositories". A repo you did
not name would then get paid model calls and a proposal comment from the bot. Ignoring it spends nothing and
writes nothing. You add a repo by naming it.

`ddra-live` does not read the list or the file. It runs the one PR you name, with `DDRA_PUSH_POLICY`, the run's cap
and the service-wide daily cap only: no repo or installation cap and no approver list. It is the operator's own
command, run by hand; anyone who can run it can also edit the file.

## The file

```toml
version = 1                      # required; the only layout so far

[installations.4242]             # the installation id (GitHub: Settings, Applications, Configure: the URL ends in it)
account = "acme"                 # optional: a label for people; nothing reads it
daily_budget_usd = 5.0           # optional: all runs of this installation, last 24 hours

[repos."acme/widget"]
push_policy = "approve_first"    # optional: approve_first (the default) or auto
daily_budget_usd = 2.0           # optional: this repo's runs, last 24 hours
approvers = ["wanda", "ops-user"] # optional: only these logins may approve; without it, any writer

[repos."acme/docs"]              # listed with no settings: approve_first, no repo cap
```

Rules, each checked at start:

- `version` must be `1`. `repos` must list at least one repo.
- Unknown keys are refused, at every level. A typo such as `daily_budget = 2` stops the start; it never loosens a
  limit by being ignored.
- Values must have the right type: a budget is a number above 0 and finite (`"2.0"` in quotes is refused).
  `push_policy` is `approve_first` or `auto`.
- Repo names are `owner/name`. Installations are keyed by their numeric id, not by the account name.
- GitHub names ignore case, so `acme/Widget` and `ACME/widget` are the same repo. Listing both is refused. The same
  holds for approver logins.
- `approvers` holds at least one GitHub login. A bot login (ending in `[bot]`) is refused there: a bot never approves.

Access, also checked at start:

- It must be a regular file of at most 1 MiB.
- Neither the file nor its folder may be writable by group or others.
- It must be owned by root, or by the user named in `DDRA_REPO_SETTINGS_OWNER` (a user name or uid).
- The service's own user must not be able to write the file or its folder. Otherwise a compromised service could
  raise its own caps or add repos, and they would hold after the next restart.

The one override is `DDRA_REPO_SETTINGS_SELF_OWNED=true`, for one Mac where the service runs as your own user. It
accepts a file that user owns and can write, and logs a warning at every start. Do not set it on a server.

On a Linux server, make it root's and readable by the service:

```sh
sudo install -o root -g ddra -m 0640 repos.toml /etc/ddra/repos.toml
# in /etc/ddra/ddra.env: DDRA_REPO_SETTINGS=/etc/ddra/repos.toml (and DDRA_REPOS empty)
```

On one Mac, put the file in `~/.config/ddra/` (mode 0600 or 0644) and set `DDRA_REPO_SETTINGS_SELF_OWNED=true`.

## Push policy

A repo's `push_policy` can only narrow the service's. `auto` holds for a repo only when `DDRA_PUSH_POLICY=auto` too.
`auto` is turned off for every ecosystem today, so every run waits for an approval either way
([THREAT_MODEL.md](THREAT_MODEL.md#auto-is-off)). The run records its policy once (`policy_step`), so editing the file
and restarting does not change the route of a run in progress.

## Approvers

Without `approvers`, any human with write, maintain or admin access may approve, as before. With it, an approval
counts only from a listed login that also has write access now. A reject (`/ddra reject`, or a review asking for
changes) still counts from any writer: it only stops a push.

The list applies to the approval comment and to the PR review. GitHub teams are not supported: reading team
members needs an App permission ddra does not ask for. List the people instead.

A machine user is a plain GitHub account (type User) that a team uses for automation. ddra cannot tell it from a
person. Without a list it approves like any writer. If that is not what you want, set `approvers` and leave it out.
Accounts GitHub marks as bots never approve.

The approval and the approver's access are read again right before the push, and again before every retry of an
unclear push (since workflow version `ddra-11`). If the approval no longer counts then, the run stops retrying and
ends `NEEDS_HUMAN approval_withdrawn_during_publish`. The earlier write may have landed, so check the PR's commits.

## Budgets

Every model call must fit every cap that applies to it, before the call:

| Cap | Set by | Counts |
|---|---|---|
| The run's cap | `DDRA_BUDGET_USD_PER_RUN` (default $2) | this run |
| All runs | `DDRA_BUDGET_USD_PER_DAY` (required by `ddra-serve`) | every run, last 24 hours |
| The installation | `[installations.<id>] daily_budget_usd` | the runs recorded for that installation, last 24 hours |
| The repo | `[repos."<owner/name>"] daily_budget_usd` | that repo's runs, last 24 hours |

`ddra-serve` refuses to start without `DDRA_BUDGET_USD_PER_DAY`. There is no default amount: only the operator knows
what a day may cost. There is no monthly cap: a daily cap bounds a month too (30 times the day), and a second window
would add a query under the same lock for little gain.

A budget in the file never raises another cap. One installation's spend never counts against another's cap.

A run's installation is the id GitHub gives for its repo when its repair begins (the same lookup that mints its
token), recorded on the run (`repair_runs.installation_id`). It is recorded once and never changed. So a repo that
is renamed, or moved to another account, never moves spend already made into another installation's scope; its
new runs count under the installation it has then. Each
cap counts what the daily cap has always counted, limited to its runs: usage rows, calls in flight and calls killed
before their usage row at their worst case, and open reservations (`src/ddra/storage/spend_scope.py`). The checks and
the reservation run under one Postgres advisory lock, so parallel runs cannot both take the last room.

The caps are read again by every attempt of a paid call, a replay after a crash included
(`src/ddra/storage/replay_check.py`). A process killed after each call and before its usage row stops paying once
the counted calls reach a cap. The round then ends over budget. See [ARCHITECTURE.md](ARCHITECTURE.md), the budget
section.

Budgets are read when the service starts. A change applies to calls after the restart, also inside runs already
in progress, because each call reads the caps again.

## Fairness between installations

Spend is kept apart; time is not. The service runs `DDRA_MAX_CONCURRENT_CHECKS` checks at once (default 1). Every
run waits for a free slot, in no set order, so one installation with many open PRs can keep another waiting. Its
daily cap bounds how much it can spend, not how long others wait. With more than one tenant, raise the slot count
if the host has the memory, or give a busy tenant its own service. A per-installation slot or a round-robin queue
is not built.

## Credentials

Each repo's GitHub client asks GitHub which installation the repo belongs to, and gets a token from that
installation scoped to that one repo (`src/ddra/github/app_auth.py`, `src/ddra/github/app_clients.py`). The token
cache is keyed by repo. A repo's client never carries another repo's token. Checked in
`tests/unit/test_installation_isolation.py`.

## Where to check

- Validation and the unlisted default: `tests/unit/test_repo_settings.py`, `tests/unit/test_runtime_repo_policy.py`.
- The allowlist in the inbox: `tests/integration/test_inbox_allowlist.py`, `tests/app/test_service.py`.
- File ownership and the Mac override: `tests/unit/test_repo_settings.py`.
- Caps per installation and repo, and a moved repo: `tests/integration/test_spend_scopes.py`.
- Approvers, machine users, and the re-check before each publish retry: `tests/unit/approval/test_approver_roles.py`,
  `tests/unit/test_pr_workflow_paths.py`.
- The caps on replay: `tests/integration/test_replay_cap.py` (in process) and `tests/faults/test_crash_loop.py` (real
  kills and DBOS recovery).
