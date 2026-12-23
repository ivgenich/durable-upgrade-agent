# What data goes where

What ddra sends out of your host, what it keeps, and for how long. For the threats behind it, see
[THREAT_MODEL.md](THREAT_MODEL.md). Everything here was read from the code; no outside auditor has checked it.

In short: parts of your repository's code go to Anthropic and are kept in your Postgres database until you prune it.
ddra sends no usage data to its author or to anyone else.

## What leaves the host

| To | What | When |
|---|---|---|
| Anthropic (`https://api.anthropic.com`, no other address) | The package name and its two versions, the test command, the end of the failing test output, and whatever the model then asks for: file lists, files, search results, test output. Also its own earlier replies in the same repair. Files of the installed packages too. | At each model call of a repair |
| GitHub | The proposal (the patch, test results, the model's summary), other comments, one commit after an approval, and the status check if you turned it on | During a run |
| The npm registry, the yarn registry or PyPI | The names and versions of the packages to install and look up | Before a repair and at each install |
| Your off-host backup target | The encrypted database dump | Only if you set `DDRA_BACKUP_COPY_TO` |
| Your alert command or webhook | The text of an alert | Only if you set one (`ddra-alert`) |
| Your trace collector | Spans: step names, times, ids, costs, token counts; no code or model text | Only if you run `python -m ddra.core.trace_export` yourself |

- **The model fallback is on by default.** Each call then allows Anthropic to answer with another of its models when
  yours declines (`server-side-fallback-2026-07-01`, a beta). `DDRA_MODEL_FALLBACK=false` turns it off: neither the beta
  nor the field is sent. `ddra-shadow` and the benchmarks do not read this setting and keep the fallback on.
- **`ddra-admin doctor --check-key`** sends Anthropic one fixed word and the model's name, with your API key. Nothing of a
  repository is in it.
- **How long Anthropic keeps what it gets** is set by your agreement with Anthropic, not by ddra.
- **A repository that is not on your list** sends nothing to Anthropic: no run starts for it.
- **The sandbox** has no network while it runs your tests.

## Secrets

The model cannot read or search files whose name says they hold a secret (`.env`, private keys, credential files).
In the other text it gets, secrets of a known form, and the values of those files, are replaced by
`[secret removed by ddra]`.

This does not catch everything. A plain `password = "..."` in a source file is sent as it is. The recorded patch is not masked either. A test, or code the model
writes, can open a secret file inside the sandbox and print it in another form. So keep live secrets out of a repository
ddra works on. The exact limits are in [THREAT_MODEL.md](THREAT_MODEL.md), T36.

ddra's own secrets (the GitHub App key, the Anthropic key, the webhook secret, the database password) never go into the
sandbox or to the model.

## What stays on the host

| Where | What it holds | How long |
|---|---|---|
| Postgres, DBOS tables | Every model reply, the patch (whole changed files), the end of each test output, and what was read from GitHub. This holds repository code. | For good, unless you run `ddra-admin prune --apply --export-audit FILE`, or `purge-repo` for one repository |
| Postgres, `audit_events` and `evidence` | State changes, who approved (login and GitHub user id), hashes, the gates' findings with file names and lines | The same |
| Postgres, `audit_events`, signed approval records (only with `DDRA_ATTEST_KEY_PATH`) | The approver's login and user id, the names of the changed files, hashes, exit codes. No code. | The same. Export them before if you want to keep them ([ATTESTATION.md](ATTESTATION.md)) |
| Postgres, `webhook_inbox` | GitHub's webhook bodies: PR text, comments, logins (webhook mode) | 14 days after they were processed |
| Postgres, `repair_runs`, `action_ledger`, `usage_records`, `call_intents` | Repository names, PR numbers, commit hashes, states, costs. No code. | For good. Neither prune nor `purge-repo` touches them: they stop a second run or a second push, and hold the spend |
| `DDRA_WORK_DIR`, run folders and Docker volumes | A copy of the repository and its packages | Until the run ends |
| `DDRA_WORK_DIR`, `runs/traces` | One file per run: step names, times, ids, costs | Until `ddra-admin prune --apply` (older than 90 days by default) or `purge-repo` deletes them. `ddra-live` keeps its own in `live/traces`; both commands cover them |
| Nightly dumps, if you set them up | The whole database, **not encrypted** (file mode 0600) | The newest 14 |
| Off-host copies | The same, encrypted with your key | Until your bucket's own rule deletes them |
| The export file of prune or `purge-repo` | What the command deleted, repository code included | Until you delete it |
| Service log | Run ids, repository names, errors. No model text on purpose; an error's text may quote a little of what failed. | 6 files of 10 MB on a Mac; 20 MB a file in compose; the journal's own rule under systemd |

**Signed approval records** leave the host only when you give them to someone. ddra sends them nowhere. A record you gave out
cannot be taken back: neither prune nor `purge-repo` reaches it, and it names the approver. The private key is a file on the
host. It is not in the database or in the dumps.

**Personal data** is what GitHub sends with a PR: logins, user ids, and the text people write in comments.

## Deleting

- **Old runs:** `uv run ddra-admin prune` shows what would go; add `--apply --export-audit FILE` to delete it, then delete
  FILE. At least 7 days are always kept; the default is 90 ([OPERATIONS.md](OPERATIONS.md#pruning)). With `--apply`
  the trace files of those runs go too.
- **One repository:** take it off your list and restart the service, so no new run starts. Then
  `uv run ddra-admin purge-repo OWNER/NAME` shows what would go, and `--apply` deletes it: the DBOS workflows, audit rows
  and evidence of its ended runs, its processed webhook bodies and its trace files. No copy is made. A run that has not
  ended, or ended in the last 24 hours, is kept whole; run the command again later. What it keeps, and why, is in
  [OPERATIONS.md](OPERATIONS.md#delete-one-repositorys-data). A repository that was renamed has runs under both names:
  purge each.
- **Not reached by either command:** the nightly dumps, the off-host copies, earlier export files, the service log, and
  what Anthropic and GitHub keep. The dumps hold the deleted rows until 14 newer ones have replaced them.
- **Everything:** stop the service, drop the database, and delete `DDRA_WORK_DIR`, the backups folder and the off-host
  copies.
- **On GitHub:** ddra never deletes its comments or commits. You can.
