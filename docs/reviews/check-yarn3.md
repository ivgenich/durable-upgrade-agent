> Written by a Claude agent (claude-opus-5-5) directed by the author, 2026-12-14: third adversarial check of the yarn v1 support (B3), at commit `c2a5f21`.
> Kept as written, except that scratch-folder and home-directory paths are replaced by `<scratch>` or removed.
> The scripts and scratch folders it names were not kept. Commit ids are from before the history rewrite
> ([COMMIT-MAP.md](../COMMIT-MAP.md)).

# Verify round 3: yarn branch (worktree-agent-aa7e93ea0660a0584, eb74ed4..c2a5f21)

Verdict: **1 BROKEN, 3 PARTIAL, the rest OK.** B1/B2 from round 1 are fixed for the shapes round 1 used, but a
`**` workspace glob still lets a workspace manifest go unscanned. A git dependency in it runs its `prepare` script
at install time, and every preflight gate returns `[]`.

Method: the yarn experiments reuse `tests/sandbox/test_yarn_bypasses.py::raw_install`. That is the service's exact
yarn command plus `LINK_CHECK`, run in the pinned `node:18-bullseye@sha256:0d9e9a8d…` image (yarn 1.22.22) with
`--network none`, read-only root, cap-drop ALL, uid 10001, and a node server on 127.0.0.1 as the registry. Scripts
are in `<scratch>/v3scripts/`. The yarn.lock parser grammar was not attacked
(out of scope).

## 1. Workspace coverage in declared_deps: BROKEN (one case) + PARTIAL

Unit table (`v3scripts/ws_unit.py`; `declared_deps.check` on the tree, empty yarn.lock, git dep in the manifest):

| Input | Result | Correct? |
|---|---|---|
| `["packages/*","!packages/x"]` (negation) | `workspace_scan_incomplete` | OK |
| `packages/{a,b}` (braces) | `workspace_scan_incomplete` | OK |
| `workspaces: "packages/*"` (string) | `workspace_scan_incomplete` | OK |
| `packages/**`, manifest at `packages/a/b` | `non_registry_dependency` | OK |
| **`packages/**`, manifest at `packages/package.json`** | **silent pass** | **BROKEN (B3)** |
| **`packages/*/**`, manifest at `packages/a/package.json`** | **silent pass** | **BROKEN (B3)** |
| object form `{packages, nohoist}` | `non_registry_dependency` | OK (container E6: yarn honours it) |
| object form, `nohoist` only | pass | OK (yarn has no workspaces then) |
| nested `workspaces` in a workspace | pass | OK (container E5: yarn 1.22 ignores nested workspaces; nothing fetched, no canary) |
| workspace package.json that is a symlink to a file | `non_registry_dependency` (followed) | OK |
| workspace *dir* symlink / dangling symlink | pass | N/A in the service: `github/checkout.py:84` drops links from the tarball, so the head tree has none |
| invalid JSON workspace manifest | `package_json_malformed` | OK |
| `bundledDependencies: ["bar"]` | pass | OK (it lists names only; it makes yarn fetch nothing) |
| `resolutions {"**/bar": git}` | `non_registry_dependency` | OK |
| `resolutions {"**/bar": "^2.0.0"}` / `{"a/**/bar": "npm:evil@1.0.0"}` | pass in declared_deps | OK overall: `scripts_check.check` flags the change as `scripts_changed` |
| `ssh://…` dep | `non_registry_dependency` (via the `/` rule) | OK |
| peerDependencies range not in yarn.lock | pass | OK (yarn v1 does not install peers) |
| dot dir `packages/.evil` named `bar` 1.0.0, `packages/a` wants `bar@^1.0.0` | silent pass | **PARTIAL (P1)** |
| root package.json named `bar` 1.0.0, `packages/a` wants `bar@^1.0.0` | silent pass | **PARTIAL (P1)** |

### B3 (BROKEN): `**` matching zero folders is missed, so a workspace manifest is never read

`src/ddra/security/declared_deps.py:80`:
`fnmatch.fnmatchcase(rel, pat.replace("**/", "*").replace("**", "*"))`. This turns `packages/**` into
`packages/*`, which cannot match `rel == "packages"`. yarn globs `packages/**/package.json`, and its `**` also
matches zero folders. The same happens with `packages/*/**` → `packages/*/*` against `packages/a`.

Repro in the container (E1, `v3scripts/ws_exp.py E1`): root `{"private":true,"workspaces":["packages/**"]}`, empty
v1 yarn.lock, and `packages/package.json` with
`"dependencies":{"bar":"git+file:///sandbox/repo/vendor/bar.git"}` (a bare repo committed in the PR; its
`prepare` is `touch /tmp/CANARY_prepare`). yarn exit 0 and **the canary was written**: install-time code ran.

Full preflight on base (same tree, no dep) vs head (`v3scripts/e1_full.py`):
`lockfiles.preflight` gives `Preflight(kind='yarn', findings=[], bumps=[])`, and `scripts_check.check`,
`npmrc_check.check` and `scripts_check.check_workspaces` all give `[]`.

The post-install check does flag it (`verify_yarn` reports the `git+file:` URL), but only after the code has run, and that
code can forge the check's input (see 3c). Precondition: the base already uses a `**` workspace glob, because a
change to `workspaces` is flagged by `scripts_check`.

Fix: treat any pattern containing `**` as also matching the folder before it. Simpler and safer: scan every
package.json outside node_modules for the range-kind rule, as `scripts_check.check_workspaces` already does, and use
the glob only for the `local` exception.

### P1 (PARTIAL): the workspace exception counts packages yarn does not link

`src/ddra/security/declared_deps.py:89` builds `local` from every manifest scanned, including the root's, and
`_glob_match` (lines 80-81) uses `fnmatch`, whose `*` matches dot folders. node-glob's `*` does not. yarn links neither the root
nor a dot-folder package, so it resolves the range live:

- E2: `packages/.evil/package.json` is `{"name":"bar","version":"1.0.0"}`, and `packages/a` has `"bar":"^1.0.0"`. Result:
  `declared_deps` returns `[]`, yarn exits 0 and fetches `http://127.0.0.1:8080/bar-1.0.0.tgz` live.
- E3: the root package.json is named `bar`, version 1.0.0, with the same result.

In both cases `verify_yarn` refuses the install (`… which yarn.lock does not have`), so the install fails closed.
Only registry ranges reach this exception (`special_range` comes first, and `satisfies` returns None for git/URL
ranges), and `--ignore-scripts` holds for registry tarballs. So this is a silent preflight pass with a working
backstop, not code execution. Fix: leave the root out of `local`, and skip dot-segments in `_glob_match`.

## 2. semver_range.py: OK (the exception itself is P1 above)

I compared 19 versions × 52 ranges (988 pairs) with npm's bundled `semver.satisfies(v, r, loose=true)` in the
node image (`v3scripts/semver_table.py`). The table covers `^0.0.1`, `^0.0`, `^0.1`, `^0.x`, `^0`, `~1`/`~1.2`/`~0.0.1`, `>=a <b`,
`>1.2`, `<=1.2`, `||` (including a trailing empty `||`), `x`/`*`/`X`/`""`, `1.x`, hyphen ranges with partials,
`=`, `v`, prerelease, build metadata, `~>`, `> 1.2.3` with a space, `01.2.3`, `<*`, `>*` and `latest`.

- **No pair where ours says True and semver does not.**
- 192 pairs come back None, which is treated as "not satisfied", so they are safe.
- Two pairs are stricter than semver (`1.2.3-beta.1` vs `^1.2.3-beta.1`, `2.0.0-0` vs `^2.0.0-0`). The docstring
  says this, and it fails safe.

Can a workspace exception wrongly accept a registry range? Not through `satisfies`. It can through which packages
count as workspaces (P1).

## 3. Post-install check

| Question | Answer |
|---|---|
| Runs in the service path? | **OK.** It is inside `checks.install` (checks.py:112, 121-124), which `round_steps.install_step` (round_steps.py:64), `round_rebuild` (:37) and `verify_steps` (:64) call. The benchmark (`bench/run.py:92`) and `cases validate` use it too. |
| Could the repo's own install exit 97/98 and be misread? | **OK.** Nothing reads 97 or 98 specially. `repair_round.py:82` treats any non-zero code as `install_failed`, and the service path always passes the fixed installer command. 98 is only made on the host, after the container exits 0. Only `cases validate` passes a case's own `cmd`, and there a self-made 97 would just be a failed install. |
| Is the result read in a way repo files could influence? | **PARTIAL (P2).** `LINK_CHECK` runs in the install container, and the record is written by that container and read by a separate read-only helper (`install_record.py:39-48`). Repo files cannot reach it while the preflight holds. Once install-time code runs (B3), it can forge the record. Repro `v3scripts/forge.py`: the git dep's `prepare` starts a background loop that writes `{"lockfileEntries":{}}` to `node_modules/.yarn-integrity`. After the install the record holds that, and `verify_yarn(V1, record)` returns **None**. In the service this is a race between yarn's final write and the container exiting; a 20 ms loop is likely to win, but I did not prove that in `checks.install` itself. A related gap: `install_record.py:67-75` accepts an empty `lockfileEntries` map even when yarn.lock has entries. Check that every yarn.lock key appears. |
| Catches a transitive range missing from the lock? | **OK, verified in the container.** E4a (root): yarn.lock holds `foo@^1.0.0` (with dependency `bar "^1.0.0"`) and has no `bar` entry. `yarn --frozen-lockfile` **exits 0** and fetches bar live, `declared_deps` gives `[]`, and `verify_yarn` refuses it. E4b, the same through a workspace, gives the same result. |
| exit 97 on a link out of /sandbox | **OK** (`test_b2_a_workspace_link_out_of_the_volume_is_refused`, and mutation M10 is killed). |
| exit 98 when npm's `.package-lock.json` differs | Code **OK**, but the test is weak: mutation M7, which drops the `integrity` comparison (`install_record.py:97`), **survives** the whole unit and integration suite. |

## 4. Fingerprint guard: PARTIAL (P3)

- **Byte-identical:** all 6 `*.expected.json` files that exist at f000e4b are byte-identical at c2a5f21.
  `real-reference-run2.expected.json` was added after f000e4b, and its only change is n 20→19 and ungraded 6→5
  (decap 6305 out).
- **Scores unchanged:** all 8 `ddra-bench score … --check` runs give rc 0: `results/runs` plus 7 runs.
- **Tracked non-JSON files under results/:** 4 `REPORT.md`, 3 `NOTICE.md`, `runs/README.md` and
  `kill-matrix-5x-local.xml`, 27 KB in total. I read them: they contain summaries, tables and JUnit lines, and no
  upstream code. The guard does not scan them (`tests/unit/test_results_no_third_party.py:50` only globs
  `*.json`).
- **The current records are clean.** No `patch_b64` remains in any real record. The largest upstream text left is
  in `real-sonnet hexo-uglify`'s `patch_diff`, at 487 bytes of `-` lines and 750 bytes of context.
- **Content can hide under the limits (P3).** In `v3scripts` (inline), `problems()` returns `[]` for:
  - a real record with `third_party`, a 7.8 KB `patch_diff` made entirely of upstream `-` lines, and a 45 KB file
    split into 8 KB strings in a list field;
  - a synthetic record whose file is split into ≤4 KB `patch_b64` parts.

  The guard is a size heuristic (`test_results_no_third_party.py:18-19, 32-36`). It catches the known field and
  file-sized blobs, not split content or a model diff that deletes a whole upstream file. The writer
  (`bench/run.py:_patch_fields`) does not produce such records today, so this is a limit of the regression test,
  not a live leak.
- **Note: history.** f000e4b, which is on `main`, and eb74ed4 still hold full upstream files in git history. For
  example, `real-sonnet-5-5-run1/sequelize__umzug__428…` is 46 KB and `real-reference-run2/reearth__resium__609…` is
  50 KB. The working tree is clean, but publishing the branch publishes those blobs unless history is rewritten.

## 5. Cases

**OK.** Command: `ddra-bench cases validate --suite real --cases decaporg__decap-cms__5178 chris48s__v8r__22 decaporg__decap-cms__6305`.
The report is copied to `reviews/validate-report-yarn3.json`.

| Case | Result |
|---|---|
| decaporg__decap-cms__5178 (yarn) | OK, trigger: install rc 0 in 117.5 s; visible 1, head 1, fixed 0 |
| chris48s__v8r__22 (npm) | OK, silent_break: install rc 0; visible 0, head 3, fixed 0 |
| decaporg__decap-cms__6305 | FAIL with install rc **98**: `yarn installed 'debug@^4.3.3' from 'https://registry.yarnpkg.com/debug/-/debug-4.4.3.tgz#c6ae…', which yarn.lock does not have` |

The 6305 failure matches its `rejected` reason in the manifest. The manifest holds 19 cases and 32 rejections.

## 6. Mutation spot-checks: 8 of 10 killed

Run in a throwaway worktree, with `__pycache__` cleared before each run.

| # | Mutation | Result |
|---|---|---|
| M1 | declared_deps reads only the root manifest | killed |
| M2 | no yarn.lock key check (`dependency_not_locked` never raised) | killed |
| M3 | non-plain globs are accepted (no `workspace_scan_incomplete`) | killed |
| M4 | the workspace exception ignores the version | killed |
| M5 | `^0.x` treated like `^1.x` | killed |
| M6 | `verify_yarn` accepts any URL | killed |
| M8 | real-suite records keep `patch_b64` | killed (`test_fingerprint`) |
| M10 | `LINK_CHECK` accepts any target | killed (Docker test) |
| **M7** | `verify_npm` no longer compares `integrity` | **survives** unit + integration (1372 passed) |
| **M9** | `_glob_match` drops the depth check | survives. This over-matches, so it is the safe direction for the scan, but it widens P1. |

## 7. Full check: OK

| Check | Result |
|---|---|
| ruff check + format | clean (412 files) |
| mypy | clean (346 files) |
| unit + integration + app (with `DDRA_TEST_DATABASE_URL`) | 1488 passed, 2 skipped (langgraph not installed; DepBench dataset test) |
| `tests/sandbox` + `tests/e2e/test_pr_flow.py` (`DDRA_REQUIRE_DOCKER=1`, DB `ddra_vyarn3`) | 199 passed |
| 8 score checks | all rc 0 |
| `ddra-bench injection --static` | rc 0 |

## Cleanup

- Both scratch worktrees (`verify-yarn3`, `verify-yarn3m`) are removed and pruned.
- DB `ddra_vyarn3` is dropped.
- Every experiment container ran with `--rm`; none are left.
- The 6 `ddra-*` volumes still present were created before this session, so I left them alone. The
  `ddra-test-egress-8b4ac389-*` containers seen mid-run belong to another session.
- Fixtures are deleted. The scripts are kept in `v3scripts/`.
- No GitHub writes, no paid calls, and no npm or yarn on the host.
