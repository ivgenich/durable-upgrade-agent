# Signed approval records

For each push a person approved, ddra can make a signed record: who approved which exact patch, on what evidence, and
which commit carries it. Anyone with your public key can check it offline, without access to your database or to GitHub.

Off by default. It changes nothing about how a run works: the record is made after the push, outside the workflow. A
failure here delays no run.

## Use it

```sh
ddra-admin attest keygen ~/.config/ddra/attest.key > attest.pub     # a new private key (0600); the public key goes to attest.pub
# set DDRA_ATTEST_KEY_PATH=~/.config/ddra/attest.key and restart ddra-serve: each push then gets a record
ddra-admin attest sign --repo owner/name                            # optional: pushes from v0.8.0 on, made before the key was set
ddra-admin attest export --repo owner/name --out records.jsonl      # or one RUN_ID; without --out they are printed
ddra-admin attest verify records.jsonl --key attest.pub --repo-dir path/to/checkout
```

Give `attest.pub` and the records to whoever should check them. ddra publishes neither. Where the key goes on each kind of
host: [OPERATIONS.md](OPERATIONS.md#signed-approval-records).

## What a check proves

| You run | What is shown when it says GOOD |
|---|---|
| `verify FILE --key PUB` | The holder of the private key signed exactly this record, and its parts agree with each other. |
| the same with `--repo-dir CHECKOUT` | Also: the commit named in it has the approved head as its only parent, and changes exactly the listed files to exactly the listed contents, with no file deleted and no mode changed. The patch hash worked out from the commit is the one approved. |
| the same with `--commit SHA` | Also: every record in the file is of the commit you asked about. |

`verify` needs no database, no settings and no network. Exit codes: 0 every record is good, 1 one is not good or could not be
checked, 2 a wrong call (a key, a file or a folder that cannot be used). `--key` can be given several times.

Without `--commit`, a good answer says that the records are good, not that they are about the commit you have in mind. Read
the commit it prints, or give `--commit`.

The checkout needs the pushed commit and its parent. A shallow clone may lack the parent: fetch it. `verify` treats the
checkout as hostile. It starts git on an empty repository of its own and gives it only the checkout's object folder (which can
point to further ones, as in a shared clone), so the checkout's config, hooks, filters, attributes and replace refs are not used. Each object is hashed again. It needs git 2.29
or later. The service image has no git: use `--repo-dir` on another machine.

Tried live on 23 Dec 2026 on a scratch pull request, with a real App and a scripted model (scenario 10 of the live matrix, code
`c02e2be`): the service was killed right after the push and started again, and it signed the record. The record and the public
half of its throwaway key are in `results/live/`. The commit is no longer on a branch, so fetch it by its id:

```sh
git clone https://github.com/ivgenich/ddra-scratch-pytest scratch
git -C scratch fetch origin 7039bdeeae26dc5fec15c0875553df3f08442b0a
ddra-admin attest verify results/live/attestation-20261223.jsonl --key results/live/attestation-20261223.pub --repo-dir scratch
```

Tried on a Linux server on 24 Dec 2026 with v0.8.0 and a real model, with systemd and with compose
([record](../results/live/linux-upgrade-2026-12-24.json)). Both records and public keys are in `results/live/` (`attestation-linux-*`).

## What it does not prove

- **That the person was the person.** The service signs, not the approver. The record says which GitHub account approved, as
  GitHub told ddra. If that account, or GitHub, was taken over, the record is still good.
- **That ddra told the truth.** Whoever holds the private key can sign any record. Whoever can write to the database can have
  a false one signed. Both are on the service's host.
- **That the patch is right.** It says that a person approved it and what the checks answered.
- **When it was signed.** The times are from the service's and the database's clocks. No outside party confirms them.
- **That no record is missing.** A push can have none (below), and an operator can leave one out of an export.
- **Anything about the commit's later life:** whether it was merged, reverted or replaced.
- **A SHA-1 collision.** Git names most commits by SHA-1, and `verify` does not look for collisions. The files themselves are
  compared by SHA-256.

It is not a GitHub artifact attestation, and `gh attestation verify` does not read it. It is in no transparency log.

## Which pushes get a record

A push has a record when ddra knows for certain that it landed, a person approved it, and every row the record needs is in
the database. ddra never fills a gap. It makes no record, and says why in the log, once, and in `attest export`:

- a push under the `auto` policy (turned off today): no person approved it;
- a run approved before v0.8.0: ddra did not keep everything the record needs;
- a push that was tried again under another approval than the first (another person or another comment): ddra cannot say for
  certain which of the two the commit rests on;
- a push whose result is unknown: no record until ddra finds the commit;
- evidence that is missing, does not match its own hash, or does not fit the approval;
- a run whose rows were pruned or purged.

The service looks every 30 seconds, at pushes of the last 7 days. For an older one, or after you corrected something, run
`ddra-admin attest sign RUN_ID`.

## What is in it

The fields: [attestation/repair-approval-v1.md](attestation/repair-approval-v1.md). A record holds the names of the changed
files, the approver's GitHub login and user id, hashes, and plain results of the checks. It holds no file content, no test
name, no text from the model and no secret. Think before you make the records of a private repository public: file names
are readable, and a hash lets someone confirm a guess of what was hashed.

Records are rows of `audit_events` (kind `attestation`). How long they stay, and how to keep them:
[DATA.md](DATA.md#what-stays-on-the-host). Export the records you want to keep before you prune or purge. Do not run `attest sign`
for a repository while `purge-repo` deletes it: a record made in that moment stays, until you run `purge-repo` again.

## The key

- An unencrypted Ed25519 key in a file that only the service's user can read. A file others can read, a missing file or
  another kind of key stops `ddra-serve` at its start.
- The key is read once, at the start. It is not logged and not stored in the database.
- **Changing it:** make a new key, point the setting at it, restart, and give out the new public key next to the old one. Old
  records stay good under the old public key. Verifiers give both: `--key old.pub --key new.pub`.
- **Lost or leaked:** [RUNBOOK.md](RUNBOOK.md#the-key-of-the-approval-records-is-lost-or-leaked).
