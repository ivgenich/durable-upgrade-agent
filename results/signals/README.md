# Candidate risk signals, measured at $0 on stored patches

Analysis only. Nothing here is wired into `ddra.security` or the workflows. Code: `src/ddra/bench/signals/`.
Everything is **in-sample**: the flag rules were written knowing which patches are wrong, on the same 30 real cases
the gates were tuned on, with no hold-out. Treat every number as a description of these patches, not an estimate
of how a signal would do on new upgrades.

## What was measured

| Signal | Question | How |
|---|---|---|
| Changed-lines coverage | Do the visible tests execute the source lines the patch changed? | The patched tree's visible tests run again in the bench sandbox (`checks.install_run`, then `checks.run_check`: tmpfs, `--network none`) with coverage on. jest: its own `--coverage` (istanbul JSON). vitest: `--coverage` with the v8 provider, only where `@vitest/coverage-v8` is already in the lockfile. Everything else: Node's `NODE_V8_COVERAGE`, mapped back through Node's source-map cache for TypeScript. Nothing new is installed. A probe in the container prints line numbers only. |
| Release-notes match | Does the patch touch the API names the bumped package's changelog names for the range? | Only the changelog file shipped inside the installed package (copied out of the install's node_modules snapshot; no network). Names = identifiers in code spans of entries with old < version <= new; "breaking" = under a heading or on a line that says breaking. |
| Run agreement | How alike are the 3 runs' patches for a case? | Jaccard index of the sets of added/removed lines (whitespace-normalised), mean over the 3 pairs; hash-only patches compared by file sha256. |

Flag rules (fixed before the full run; a two-case trial ran first): coverage `any_uncovered` (at least one changed
source line not executed) and `half_uncovered` (under half executed); notes `breaking_untouched` /
`all_untouched` (names exist, patch touches none); agreement `disagree` (case mean Jaccard < 0.5). A patch a signal
cannot measure is counted apart with its reason, never as "not flagged".

## Patches

77 model patches keep a body (real Sonnet runs 1 to 4: 71 diffs; synthetic LangGraph run: 6) plus the 25 human
fixes of `real-reference-run3` (rebuilt from the built cases and checked against the recorded sha256s). The other
model patches in the repo (synthetic Sonnet runs 1 to 3, injection model runs, and the 29k 3418 and decap-cms 5178
records of runs 2 to 4) keep hashes only, so coverage and notes cannot be measured on them.

Groups (runs 2 to 4 unless "older"): `still_wrong` = accepted under today's gates and wrong (7: stylelint_d 185 x3,
709 x3, 29k 3418 x1); `react_element` = the 3 react-element-to-jsx-string 305 patches the new expected-value gate
now stops; `correct_accepted` = 34; `older` = run 1 and the LangGraph run; `human_accepted` / `human_rejected` =
the human fixes by the recorded C0 decision.

**Mixed basis (found by a review, Dec 2026).** `accepted_today` in `patches.jsonl` was computed with the gates as
they were when this analysis ran, before the importer check was narrowed. So `correct_accepted` (34) is the correct
patches those gates accepted, while `still_wrong` (7) matches today's gates. Under today's gates 51 correct patches
are accepted: the other 17 (the patches the narrowed importer check no longer stops) sit in `model_rejected` and are
outside the false-alarm column below. On them: coverage `any_uncovered` 2/14 measurable (3 not measurable: borp),
`half_uncovered` 0/14, agreement `disagree` 8/17. With them the false-alarm figures on today's basis are coverage
`any_uncovered` 2/35 and agreement `disagree` 11/49. Also, "correct" here means "passes the hidden tests", and 13 of
the 30 real cases have no hidden tests (`hidden_tests` in `benchmarks/real/manifest.json`; their grading re-runs the
visible tests): 14 of the 34 and all 17 of those patches are on such cases. All 3 agreement flags in the table's
correct column are too.

## Results (flagged / measurable, Wilson 95%; pooled runs repeat the same cases, so intervals are too narrow)

| Signal | still wrong (7) | react-element (3) | correct accepted (34) | human fixes (25) |
|---|---|---|---|---|
| coverage `any_uncovered` | 2/6 (0.10-0.70), 1 case of 2 | 0/0: no source change | 0/21 (0.00-0.15) | 8/20 (accepted 2/5, rejected 6/15) |
| coverage `half_uncovered` | 0/6 (0.00-0.39) | 0/0 | 0/21 (0.00-0.15) | 4/20 |
| notes `breaking_untouched` | 0/0: no notes | 0/0: no notes | 0/3 (hexo-uglify only) | 0/1 |
| agreement `disagree` | 3/6 (0.19-0.81), 1 case of 2 | 3/3 (0.44-1.00) | 3/32 (0.03-0.24), 1 case of 11 | not applicable |

Full tables per group: `signals.json` (`tables`); per patch: `patches.jsonl`. Older model data: coverage flags 1/8
correct (LangGraph `default_to_named_export`, a correct patch whose second importer no visible test loads) and 0/2
of run 1's wrong stylelint patches.

## Limits

- 29k 3418 (one of the 7) keeps hashes only: no coverage, no notes; its three runs' hashes differ, so agreement is
  unknown.
- Changelogs: 2 of the 28 bumped packages ship one in their tarball (terser, axios); axios's has no entry for
  1.19.0. Release-notes match is effectively unmeasured.
- Coverage not measurable: type-check-only visible checks (tslint-to-eslint-config, resium x2), borp (its runner
  sets `NODE_V8_COVERAGE` itself), podium (its visible tests fail under coverage but passed when recorded).
- Human fixes: many fail the old visible tests (the test-oracle artefact in docs/EVALUATION.md), so their coverage
  comes from failing runs.
- Lines no statement or source map covers (imports, types, comments) count as "unknown", not as uncovered.

## Reproduce

```
uv run python -m ddra.bench.signals.cli coverage   # Docker; needs the real cases built under .cache/real
uv run python -m ddra.bench.signals.cli report     # writes this folder
```
