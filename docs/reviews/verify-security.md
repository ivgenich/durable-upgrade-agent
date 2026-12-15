> Written by a Claude agent (claude-opus-5-5) directed by the author, 2026-12-14: second agent re-checking every finding in review-security.md, at commit `f9cd634`.
> Kept as written, except that scratch-folder and home-directory paths are replaced by `<scratch>` or removed.
> The scripts and scratch folders it names were not kept. Commit ids are from before the history rewrite
> ([COMMIT-MAP.md](../COMMIT-MAP.md)).

# Adversarial verification of review-security.md (durable-upgrade-agent @ f9cd634)

Method: re-read every cited file myself; own $0 experiments (`v_h1.py`, `v_h1b.py`, `v_gates.py`, `v_m4.py`, `v_l4.py`
in this folder) calling the project's pure functions via `uv run python`. No service start, no GitHub, no paid calls,
no repo edits. Reviewer's scripts were not reused.

Cross-cutting context that changes several severities:
- Default policy is `approve_first`: a writer sees the diff and types the hash before any push.
- THREAT_MODEL "What stays exposed" 1, 6, 8 already concede that the bumped package's own code runs in CI with
  Actions secrets once our (approved) commit lands. So for A-pkg, a model-written exfil line (M1/M3) adds little:
  the malicious package can do the same thing from its own code in that CI run.
- Operator guidance already says `auto` is safe only if no repo's CI holds secrets, and to require a human review to
  merge via branch protection.

## Verdicts

| ID | Verdict | Final severity | Reason |
|---|---|---|---|
| H1 | CONFIRMED | HIGH | `unsafe_regex` returns None for `.*.*.*.*.*.*.*.*\x01` (8 quantifiers allowed, `tool_executor.py:86`). My run via `_search`: 35-char line 1.91 s, 2nd thread got 1 tick vs ~38 expected (Python 3.14.10, GIL enabled). The deadline is checked only between lines (`:106`), so one long line never yields. `ddra-serve` is one process (main.py: uvicorn + drainer + DBOS threads), so all intake/drain/runs stall. Replay claim holds: `model_turn_step` is a `@DBOS.step` (recorded), but `run_tool_batch`/`execute` are plain code inside the `repair_round` workflow, so recovery re-runs the same search. DBOS default max_recovery_attempts=100; drainer STALL_S=8 days and is itself starved. Precondition: model must emit such a pattern (injection). Worse than reported: even `.*.*.*z` (3 quantifiers) on a 2,000-char line ran >60 s without returning. T24 is false as written. |
| M1 | CONFIRMED | LOW (MEDIUM under `auto`) | Reproduced 12 bypasses (`globalThis['fe'+'tch']`, `const g=fetch`, `require('ht'+'tp')`, `require(/**/'http')`, `(0,eval)`, `Function(c)()`, `const {env}=process`, `Reflect.get`, `fs`, `undici`); controls `fetch(u)`, `eval(c)`, `process.env.X` fire. Regex gate is defence in depth; approver sees the line; and for A-pkg the package itself already runs in CI with secrets (exposed items 6/8), so marginal gain is small. |
| M2 | CONFIRMED | LOW | Reproduced: `function it(){}`, `(it).skip`, `if (false) it(`, `/'/; it.skip(` (lexer), non-empty catch, `p.exit(0)`, Proxy `assert` all give no finding; control `it.skip` and `process.exit(0)` fire. Heuristic gate, human sees diff (T16). Doc issue: T14 / SECURITY.md word it as "block". |
| M3 | CONFIRMED (part 1) / BY DESIGN (part 2) | LOW | All 7 production paths return `is_test_file=True`; egress in `lib/test.js` gives no finding. Part 2 (no egress rule in real test files) is an explicit design choice in `patch_integrity.py` docstring ("Non-test source may not gain..."), not a bug; it is however not stated in THREAT_MODEL. Same approve-first / A-pkg-already-in-CI limits as M1. |
| M4 | CONFIRMED | MEDIUM | `HIDDEN_CHARS` misses U+3164, U+115F, U+FFA0, U+061C (a real bidi mark), U+00AD, U+180E, U+FE0F, U+E0061, U+2800, U+00A0, U+3000, Cyrillic; controls U+200B/U+202E/U+2066 match. This targets the human approver, the layer every other gate falls back to, so it keeps MEDIUM. T20 overstates. |
| M5 | CONFIRMED (by reading) | LOW-MEDIUM | HMAC covers body only (`signature.py`), dedup is on unsigned `X-GitHub-Delivery` (`inbox.py` ON CONFLICT). `_start` skips `has_run_for_head` only for `reopened` and `runs.create(generation=None)` takes count(*) as next generation, so each replay with a fresh delivery id creates `:g<n>` while the PR is open, head unchanged and no run active; `pr_run` then re-reads the live PR, so it runs fully (sandbox + model ≤ $2). Replaying opened/synchronize does NOT create runs. Preconditions: a captured signed `reopened` body (live record used a smee.io relay, a test setup, not documented guidance) or triage access to close/reopen (a deliberate human act). No integrity impact. T2 is only true per delivery id. |
| M6 | CONFIRMED (by reading) | LOW | Only `budget_usd_per_run` (config.py:26), usage summed per run_id, `DBOS.start_workflow` with no queue. But T15's control text explicitly says "Per-run dollar cap", so this is a missing aggregate cap (hardening), not a contradicted claim. Rebase-frequency estimate (N x M) depends on Dependabot/Renovate rebase settings and is not verified. |
| M7 | CONFIRMED (by reading) | MEDIUM | `run_argv`: tmpfs 768m and `fsize` per file only; check volume is a plain disk volume (volumes.py docstring admits it); compose keeps `ddra-pgdata` on the same Docker disk. A-pkg's own test-time code (no injection needed) can write N x 512 MiB for the timeout. Transient (volume removed after the check) but can PANIC Postgres. T9's control text does say per file; the threat row reads as covered. |
| M8 | PLAUSIBLE | LOW (MEDIUM under `auto` without branch protection) | Confirmed no `auto_merge` reference under `src/` and pr_workflow goes approval -> PUBLISHING. GitHub keeping auto-merge enabled after the App's push is plausible (App has write) but not tested. Under default `approve_first` a writer has approved the exact bytes; the operator guidance already says to require a human review via branch protection, which also gates auto-merge. The service itself still never merges (T19 true). Worth a line in "What stays exposed". |
| L1 | CONFIRMED (by reading) | LOW | `_publish` runs `find_commit_by_op_key` first; `_is_ours` checks parent + trailer only; op_key `{run_id}:commit:1` (github_steps.py:70) is derivable. Needs write access and a seconds-wide window between approval and publish; gain is a false ledger/audit entry. |
| L2 | PLAUSIBLE | LOW | `find_decision` binds approval to hash, writer, order, head, not to which comment the writer read; proposal re-check is first line only (decision.py:70-71). Social-engineering only. |
| L3 | CONFIRMED (by reading) | LOW | `_check_entry` checks `resolved` prefix only (name not bound to URL path); preflight reads only `package-lock.json` (no shrinkwrap, while path_policy knows the name); `scripts_check` watches root `scripts/packageManager/engines` only. Needs PR-content control; install has no scripts and no network beyond registry. T11 overstated for workspaces/embedded tool config. |
| L4 | CONFIRMED | LOW | `write_refusal` returns None for `scripts/test.js`, `test/setup.js`, `__mocks__/lodash.js`, `jest-preset.js`, `config/jest/transform.js`, `src/jest.setup.js`, `.pnp.cjs`, `.eleventy.js`; `jest.config.js` and `.eslintrc.js` refused. Mitigation holds: `_edit` calls `tree.read` first, so only existing files. T12 "never a tool config file" overstated. |
| L5 | CONFIRMED (by reading) | LOW | `normalize` refuses only NUL/backslash; `normalize("src/a\n@@...x.js")` passes and `write_refusal` is None; `file_diff` emits the raw path and `visible()` keeps `\n`. Needs a file with a newline in its name already in the repo, and the model to edit it. |
| L6 | CONFIRMED | LOW | `MAX_LINE_CHARS = 1_000` (diff_limits.py:15); a fenced code line of ~900 chars scrolls off-screen in a GitHub comment. |
| L7 | CONFIRMED | INFO | `valid_signature('s', b'x', 'sha256=é')` raises `TypeError` -> 500 instead of 401. Unauthenticated noise only. |
| L8 | CONFIRMED (by reading) | LOW | `route` returns no PR number for `issue_comment`/`pull_request_review`; `_route` -> `_active_runs(repo, None)` wakes every active run in the repo. Rate-limit spend only. |
| L9 | PLAUSIBLE (archive) / CONFIRMED (symlinks) | LOW | `post_proposal_step` diffs against `head_dir` from the tarball; `.gitattributes` export-subst/eol/ident can make tarball != blob, so the commit can carry changes the diff does not show (repo-derived, not attacker-chosen). `_members` skips links silently (checkout.py: "links, devices: skipped") while T12/DECISIONS say "rejected". Doc accuracy. |
| L10 | CONFIRMED | LOW | DBOS 3.7.0 `_serialization.py` uses `pickle.loads`; default password `ddra` on 127.0.0.1:55432. Needs local access. |
| L11 | CONFIRMED | LOW | `node:24-bookworm-slim`, `alpine:3.23`, `postgres:19`, actions `@v5/@v7` by tag; only `PROXY_IMAGE` has a digest. |
| L12 | CONFIRMED (by reading) | INFO | Proxy tunnels to the fixed `ALLOWED_HOST` without SNI inspection; proxy on default bridge. No repo code runs in the install container (`--ignore-scripts`), so depth only. |
| L13 | CONFIRMED | LOW/INFO | Lone surrogate -> `UnicodeEncodeError` not in the caught tuple (tool_executor.py:166) -> run FAILED (fails closed). node_modules read has no size cap before the 40k cut, bounded by the install's 512 MiB fsize. Other bullets accurate and minor. |

## "Claims the code does not back" table

| Claim | Verdict |
|---|---|
| T24 ReDoS prevented | CONFIRMED false (H1); even 3 adjacent `.*` hang. |
| T14 / SECURITY.md weaker tests blocked | CONFIRMED overstated (M2, M3). |
| T20 hidden characters escaped | CONFIRMED overstated (M4). |
| T2 replayed deliveries | CONFIRMED overstated for `reopened` with a fresh delivery id (M5). |
| T15 spend bounded | WEAK: control text already says per run; missing aggregate cap only. |
| T9 disk filling contained | PARTIAL: control text says per file; threat row reads as fully covered. |
| T16 / never-merge | PARTIAL: "never merges" is true; "a human reviews" relies on operator branch protection, already in guidance; auto-merge not mentioned. |
| T12 never a tool config file | CONFIRMED overstated (L4); mitigated by existing-file-only edits. |
| T11 head scripts equal base | CONFIRMED root-only (L3). |
| "Symlinks rejected" | CONFIRMED: silently dropped, not rejected (L9). |
| "Exactly what would be pushed" | PLAUSIBLE, archive attributes only (L9). |

## Nothing refuted

No finding is wrong on the facts. Changes are to severity: M1, M2, M3, M6, M8 drop to LOW under the default
`approve_first` policy and given exposed items 6/8; M5 drops to LOW-MEDIUM (needs a leaked signed body or triage
access, no integrity impact).

## Surviving findings, ranked

1. H1 (HIGH) - service-wide, restart-persistent hang from one model tool call; unaffected by approve-first.
2. M4 (MEDIUM) - invisible/homoglyph characters defeat the human approver.
3. M7 (MEDIUM) - A-pkg test code can fill the shared Docker disk, no injection needed.
4. M5 (LOW-MEDIUM) - unbounded paid regenerations via replayed/real `reopened`.
5. M1, M3, M2 (LOW; MEDIUM under `auto`) - regex gates bypassable; doc overstates them.
6. M8, M6, L1-L6, L8-L11, L13 (LOW); L7, L12 (INFO).

## NEW (missed by the reviewer)

- NEW-1 (strengthens H1, MEDIUM-HIGH on its own): the safe threshold is far below 8. `re.search(r".*.*.*z", "x"*2000)`
  did not return within 60 s (3 quantifiers). So a benign-looking model pattern with a few adjacent wildcards on one
  minified or lockfile line can hang the service without any injection. Lowering MAX_QUANTIFIERS does not fix it;
  needs a linear-time engine or a killable subprocess.
- NEW-2 (doc, LOW): THREAT_MODEL does not state that test files are exempt from egress rules (design choice in
  `patch_integrity.py`), nor that the gates are lexical heuristics; readers of T14 will assume semantic checks.
