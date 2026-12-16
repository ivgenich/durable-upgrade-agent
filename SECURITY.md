# Security policy

## Reporting a problem

Please report security issues privately through GitHub's
"Report a vulnerability" button on this repository (Security tab → Advisories).
Do not open a public issue for a security problem.

Include what you did, what happened, and what you expected. A proof of concept helps.
This is a one-person project. I aim to reply within 7 days.

## Scope

In scope:

- Ways to make the service write to GitHub more than once for one operation, or write to the wrong branch. The
  known case of a lost answer to our write followed by a force-push of the branch back is now checked against
  GitHub's activity log on the retry (T18 in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md)); that check is tested on
  the fake GitHub only.
- Ways to make it push before a human approved the exact patch hash when `DDRA_PUSH_POLICY=approve_first`. The
  approval is read again right before the first write; a crash between that read and the write replays the
  recorded read, and publish retries after the first write are not re-checked (T17).
- Ways for repo content, package code or model output to escape the sandbox, reach the network from a test run,
  read tokens or keys, or write any file outside the write allowlist (only JS/TS source and test files in an npm
  project, only `.py` and `.pyi` files in a Python project; never `.git`, `.github`, CI files, `package.json`,
  `pyproject.toml`, a lockfile, `.npmrc`, hooks, `node_modules`, hidden files, tool config or test harness setup
  files such as `conftest.py`; see `src/ddra/core/path_policy.py` and `src/ddra/ecosystems/python/paths.py`).
- Ways to make the proposal comment show something other than the exact bytes that would be pushed, or to get a
  patch past the diff limits in `src/ddra/security/diff_limits.py` (hidden characters, look-alike letters in code,
  long lines).
- Ways to hang or crash the service from repo content or model output (for example through `search_code`).
- Ways to forge a webhook, or to replay one so that it starts a run or approves a patch. (A signed body sent again
  under a new delivery id is stored again by design and starts nothing new; see T2 in
  [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).)
- Ways to make the service merge a pull request.

The patch gates (egress rules, test-weakening rules, hidden-character and look-alike checks) are text-pattern
heuristics with known bypasses, listed in "The gates are heuristics" in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).
Known misses include a regex with a quote that switches the expected-value check off for a file, skip spellings
the rules do not list, and an `uncaughtException` handler in a source file. npm projects have no per-test outcome
check, so nothing behind the rules notices a test that stopped running. Under `approve_first` the human approver is
the real control.
A new bypass is welcome as a report, but it is a hardening item, not a vulnerability, unless it also defeats the
human approver under `approve_first` (for example by making the diff show something other than what is pushed).
Under `DDRA_PUSH_POLICY=auto` the gates are the only control for the runs `auto` applies to, which is why `auto` is
documented as safe only where CI holds no secrets. `auto` does not apply to npm and yarn runs, or to Python repos
that run their own test script: they have no per-test outcome check, so they still wait for an approval.

Out of scope:

- Risks listed under "What stays exposed" in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md), such as new package code
  running in CI on a bot PR, `pull_request_target` workflows, a human re-running CI with secrets, or the
  dependency install reaching the package registry (registry.npmjs.org, or pypi.org and files.pythonhosted.org for
  Python: the only hosts its proxy allows) and other sites served from the same CDN addresses.
- Supply-chain checks this project does not claim to do (signatures, provenance, SBOM, OSV).
- Problems in Docker, DBOS, Postgres, GitHub or the Anthropic API themselves. Please report those upstream.

## Never-merge rule

The service has no code that merges a pull request. GitHub has no "write but not merge" permission, so the App's
token could merge; what the code enforces is narrower:

- No merge call exists under `src/`. `tests/unit/test_never_merge.py` searches every file there for one (REST merge
  paths, GraphQL merge and auto-merge mutations, `merge_method`) and fails if it finds one.
- The run state machine has no merged state. The last success state is `APPROVED_AWAITING_HUMAN_MERGE`.

That covers the service's own code, not GitHub. Operators should protect the default branch and require a human
review, so a merge needs a person whatever any App or workflow does.
The service hands a PR with GitHub auto-merge armed to a human (`auto_merge_enabled`): it reads the state just
before its push, on every CI and review poll, and when an `auto_merge_enabled` webhook arrives. That is detection,
not prevention. Handing over does not disarm auto-merge, so GitHub still merges our commit when CI goes green, with
no PR review; without the webhook the next poll can be up to 15 minutes away under `ddra-serve`. Merge queues and
auto-approve workflows are not checked. Disable auto-merge for Dependabot
and Renovate PRs there, or require a review that auto-merge cannot satisfy.
A code path that merges, or a way to trigger one, is a security bug. Please report it.
