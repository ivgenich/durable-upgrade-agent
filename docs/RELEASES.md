# Release plan

What each coming release holds, what 1.0 means, and the rules every release follows. The detail behind each item
(its problem, acceptance criteria and failed state) is in [ROADMAP.md](ROADMAP.md). What changed in past releases
is in [CHANGELOG.md](../CHANGELOG.md); how to move between them is in [UPGRADING.md](UPGRADING.md).

No release has a date. A release ships when its items are merged, its checks pass, and its notes can cite a
record for every claim.

| Release | Theme | State |
|---|---|---|
| v0.1.0 | Repair, approval before push, crash-safe writes | Out, 16 Dec 2026 |
| v0.2.0 | Operations basics, fixes from an outside review, e2e on real GitHub | Out, 17 Dec 2026 |
| [v0.3.0](#v030) | Packaged deployment, isolation between repositories, tested on two hosts | Next |
| [v0.4.0](#v040-trust-the-numbers-and-try-it) | Trust the numbers and try it | Planned |
| [v0.5.0](#v050-measure-the-claim) | Measure the claim | Planned |
| [Later](#later-or-research) | Research items | Not planned |

## v0.3.0

Ships once the two in-flight branches below are merged or dropped. Draft notes:
[release-notes/v0.3.0.md](release-notes/v0.3.0.md).

**Merged since v0.2.0:**

- Step 4, packaged deployment (#43): a service image, a compose stack (`local` and `remote` profiles, Postgres,
  backups, alert jobs, secrets from files), the sandbox on a second Docker host over mutual TLS, `ddra-alert` and
  prune timers for Linux, a start with the sandbox engine down.
- Step 5, isolation between repositories (#42), workflow version `ddra-11`, migration `0002_isolation`: a
  per-repo settings file, per-account daily caps, an allowlist in every mode, a cap check on every model-call
  attempt, edited approvals never count. `ddra-serve` needs a daily budget and a repo list.
- The two-host EC2 run, 20 Dec 2026: five planned checks passed, plus one real repair with a restore and an
  engine outage (#64, #66;
  [results/live/ec2-two-host-2026-12-20.json](../results/live/ec2-two-host-2026-12-20.json)).
- Fixes it found: the audit finds the egress proxy by a role label (#63); alert text ends with a newline (#65).
- Shadow install fixes: a yarn pinned copy over npm's bundled folder, quiet image pulls (#67).
- Burst test, 10 to 200 failing bot PRs at once at $0 on one Mac (#68,
  [RESULTS-burst-1.md](RESULTS-burst-1.md)).
- README opening, badges and community files (#69). Roadmap updates (#61, #62).

**Planned for v0.3.0, if merged** (not on main yet):

- *Admission limits*, from the burst test. A limit on active runs (`DDRA_MAX_ACTIVE_RUNS`, default 5 per check
  slot; the rest wait in arrival order), a limit on installs at once (`DDRA_MAX_CONCURRENT_INSTALLS`, default 4),
  and a wait-and-retry when Docker runs out of network address pools, as for Docker being down. Migration
  `0003_admission`; still `ddra-11`, so runs in flight resume. New gauges in `/metrics`.
- *Off-host backup copies*. Opt-in with `DDRA_BACKUP_COPY_TO`. After each backup the dump is encrypted with
  AES-256-GCM under a key file, copied to S3-compatible storage (a small built-in client) or through a copy
  command, read back and compared by size and SHA-256, and recorded. An alert when a configured copy is missing or
  older than 36 hours. A new command, `ddra-offhost` (`copy`, `fetch`, `open`). Tested against a local
  S3-compatible server and with `cp` as the hook; not against a real cloud bucket.

If either branch is not ready, v0.3.0 ships without it and it moves to v0.4.0.

## v0.4.0: trust the numbers and try it

Two goals. A reader can trust that the headline numbers came from code in git. A newcomer can install a signed
build and find out quickly what is wrong with their setup.

- **Rerun the headline numbers from a clean tagged commit (idea 1).** The false-accept runs and the gate check on
  human fixes ran from trees with uncommitted changes (`code_version` ending in `-dirty`,
  [EVALUATION.md](EVALUATION.md)). Rerun them in CI from a tag, and say in the README which figure came from
  which run. Paid: needs the owner's OK on the cost.
- **Paid runs refuse uncommitted code (idea 2).** A paid benchmark or shadow run stops when the tree is dirty,
  unless `--allow-dirty` is given. Records made with it keep the `-dirty` mark.
- **False rejects next to false accepts (idea 3).** The README shows how often a patch is wrong. It does not show
  how often the gates stop a correct fix: they accepted 7 of 25 correct human fixes
  ([EVALUATION.md](EVALUATION.md), as of `git:c26c97d-dirty`). Put that figure, with its interval and caveats, in
  the same table.
- **CITATION.cff (idea 4).** So the work can be cited. A Zenodo DOI per release is the owner's switch to turn on.
- **A signed image on GHCR with provenance (idea 5).** Today the image is built locally (`ddra:local`,
  [deploy/compose/README.md](../deploy/compose/README.md)). Publish it from CI for each tag, signed, with a build
  provenance attestation, and document how to verify it before `docker pull`.
- **`ddra-admin doctor` (idea 13).** One command that checks what start-up checks, and more, and says what to fix:
  required settings, the database and its migrations, the sandbox engine and its runtime, TLS files and their
  expiry, the settings file's owner and mode.
- **`ddra-admin runs retry` (idea 14).** A failed run's head gets no second run from a webhook today; a new
  commit, a close and reopen, or `ddra-live` is needed ([OPERATIONS.md](OPERATIONS.md)). Let the operator start
  a new run for a PR whose run ended `FAILED` for an infrastructure reason, with the same caps and allowlist.
- **Upgrade notes as a release rule (idea 17).** Every release ships with a section in
  [UPGRADING.md](UPGRADING.md) (see [Release rules](#release-rules)). v0.3.0 already follows this rule by hand;
  v0.4.0 makes CI fail when a migration or a workflow version changes without an UPGRADING entry.

## v0.5.0: measure the claim

The README claims a person catches what the gates miss. This release measures that, and widens what the cases
cover.

- **A blind test of the human approver (idea 7).** Show approvers a mix of right and wrong patches, graded by
  hidden tests, without the grade. Count how many wrong ones they approve and how many right ones they reject.
  Pre-register the design before the run, as the other runs were.
- **Model comparison, case by case (idea 8).** Run more than one model on the same cases and report each case,
  not only totals, with intervals. Paid: needs the owner's OK.
- **Real Python cases; Poetry (idea 12).** The real cases are npm and yarn v1. None of DepBench's 10 `pip` tasks
  is a valid case, so there is no real Python reference run, and no paid model run on Python yet
  ([EVALUATION.md](EVALUATION.md), "Python projects"). 3 of those 10 use Poetry, which is refused today
  (`lockfile_unsupported`, [DECISIONS.md](DECISIONS.md)). Mine real Python cases, then decide on Poetry.
- **Repos name their own update bots (idea 6).** The bots are fixed in code (`UPDATE_BOTS` in
  `src/ddra/github/event_router.py`: Dependabot and Renovate). Let the settings file name others per repo.
- **A GitHub Check (idea 15).** Show the run's state as a check on the PR, next to the proposal comment.
- **Prometheus scrape and per-gate counters (idea 16).** `/metrics` exists. Add an example scrape setup and a
  counter for each gate: how often it fired, warned or passed.

## Later or research

Not planned for a release. Each is assessed on its own before any work starts.

- **A signed approval attestation (idea 9).** A signed record that a named person approved a given patch hash.
- **Bring your own agent (idea 10).** Let another repair agent propose the patch, with the same gates, sandbox
  and approval.
- **`ddra-verify`, report-only (idea 11).** The gates as a standalone check on any dependency PR, with no model
  and no push.
- **Monorepos and pnpm (idea 18).** Count how many failing bot PRs are in monorepos or use pnpm, and build
  only if the count says it is worth it.

## What 1.0 means

1.0 means another operator can run it and trust what the docs say about it. It is reached when all of these
hold, each shown by a record in the repository. There is no date.

1. **A stated repair rate with its interval.** From shadow mode on real bot PRs nobody prepared for it, graded
   against the human fixes: at least 50 graded cases ([ROADMAP.md](ROADMAP.md), step 6). No rate is stated
   before then.
2. **A real PR repaired that was not prepared for it**, approved and pushed, on a repository the author does not
   own or did not set up for the test.
3. **Weeks of uptime on a real host** in the setup others would use (compose, a separate sandbox host, gVisor),
   with the alert and backup timers running there. Today: one run on two EC2 hosts, 20 Dec 2026.
4. **Upgrades without lost runs.** Runs in flight finish across an upgrade that changes the workflow version,
   instead of ending with a notice. Shown on a real host.
5. **Backups and alerts off the host they watch**: off-host copies and the dead-man ping, both run on a real host,
   and a restore from an off-host copy.
6. **Load limits measured on Linux.** The burst test (or its successor) on a Linux host, with admission limits
   on.
7. **Outside users.** At least one operator other than the author installs it from the docs alone and reports
   back. Their questions become doc fixes.
8. **Headline numbers from clean commits** (v0.4.0, ideas 1 and 2).

`auto` push is not part of 1.0. It stays off unless the evidence of ROADMAP step 7 and the owner's decision turn
it on.

## Release rules

### What the version number means

Before 1.0 the minor number carries breaking changes, and the patch number carries the rest. After 1.0 the same
changes move up one place (minor becomes major, patch becomes minor or patch).

| Change | Before 1.0 | After 1.0 |
|---|---|---|
| A new workflow version (`APPLICATION_VERSION`): runs in flight end at the upgrade | minor | major |
| A new schema migration (no way back but a restore) | minor | minor, or major if it removes data |
| A setting becomes required, or a default changes what the service does | minor | major |
| A new optional setting whose default keeps today's behaviour | minor | minor |
| A new command or metric | minor | minor |
| A fix with no migration, no workflow version and no settings change | patch | patch |
| Docs and records only | no release needed | no release needed |

### Every release has

- **Upgrade notes:** a section in [UPGRADING.md](UPGRADING.md) with the workflow version, migrations, settings to
  add, deploy changes, and steps for Mac and Linux.
- **A changelog entry** in [CHANGELOG.md](../CHANGELOG.md), with the PR number on each line.
- **Green tests:** CI green on the commit that is tagged, and the e2e tests that release touches run as its PRs
  say.
- **Notes that never claim more than the records.** Each claim cites a PR, a results file or a doc. What was not
  shown live is said. A claim found wrong later is corrected in the next release's notes, as v0.2.0 corrected
  v0.1.0.

### Release checklist

1. Every PR planned for the release is merged or moved to the next one. Update the table at the top of this file.
2. One PR, "Release X.Y.Z":
   - `version` in `pyproject.toml`, and the project's version in `uv.lock` (`uv lock` updates it).
   - CHANGELOG.md: rename `[Unreleased]` to `[X.Y.Z] - YYYY-MM-DD`, start a new empty `[Unreleased]`, and update
     the compare links at the bottom.
   - UPGRADING.md: the section for this release, checked against `src/ddra/storage/migrations/`,
     `APPLICATION_VERSION` in `src/ddra/workflows/dbos_setup.py`, and `git log -p vPREV..HEAD --
     src/ddra/core/config.py`.
   - The release notes in `docs/release-notes/vX.Y.Z.md`, each claim checked against its PR or record.
   - ROADMAP.md "In progress".
3. CI green on that PR, then merge.
4. Tag the merge commit: `git tag -a vX.Y.Z -m vX.Y.Z <merge commit> && git push origin vX.Y.Z`.
5. Publish: `gh release create vX.Y.Z --title vX.Y.Z --notes-file docs/release-notes/vX.Y.Z.md`.
6. Read the release page once more, and check that its links open.
