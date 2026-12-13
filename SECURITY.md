# Security policy

## Reporting a problem

Please report security issues privately through GitHub's
"Report a vulnerability" button on this repository (Security tab → Advisories).
Do not open a public issue for a security problem.

Include what you did, what happened, and what you expected. A proof of concept helps.
This is a one-person project. I aim to reply within 7 days.

## Scope

In scope:

- Ways to make the service write to GitHub more than once for one operation, or write to the wrong branch.
- Ways to make it push before a human approved the exact patch hash when `DDRA_PUSH_POLICY=approve_first`.
- Ways for repo content, package code or model output to escape the sandbox, reach the network from a test run,
  read tokens or keys, or write any file outside the write allowlist (only JS/TS source and test files; never
  `.git`, `.github`, CI files, `package.json`, the lockfile, `.npmrc`, hooks, `node_modules` or tool config files;
  see `src/ddra/sandbox/path_policy.py`).
- Ways to make the proposal comment show something other than the exact bytes that would be pushed, or to get a
  patch past the diff limits in `src/ddra/security/diff_limits.py`.
- Ways to forge or replay a webhook so that it is accepted.
- Ways to make the service merge a pull request.

Out of scope:

- Risks listed under "What stays exposed" in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md), such as new package code
  running in CI on a bot PR, `pull_request_target` workflows, a human re-running CI with secrets, or the
  dependency install reaching the network (Release 1 installs on Docker's default network).
- Supply-chain checks this project does not claim to do (signatures, provenance, SBOM, OSV).
- Problems in Docker, DBOS, Postgres, GitHub or the Anthropic API themselves. Please report those upstream.

## Never-merge guarantee

The service never merges a pull request. GitHub has no "write but not merge" permission, so this is enforced in code:

- No merge call exists under `src/`, and `tests/unit/test_never_merge.py` fails if one appears.
- The run state machine has no merged state. The last success state is `APPROVED_AWAITING_HUMAN_MERGE`.

Operators should still protect the default branch and require a human review, so the rule holds for every actor.
A code path that merges, or a way to trigger one, is a security bug. Please report it.
