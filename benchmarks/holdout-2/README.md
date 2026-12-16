# Hold-out 2: mined real cases with hidden tests, kept out of all gate tuning

The split rule below was written and committed on 2026-12-16, after mining started and before any new pick was
validated. The case list is added later in `manifest.json`, by this rule only. Nobody looked at the human fixes to
choose cases.

## Which cases can count

A case counts only if all of these hold:

1. It is a new pick of the 2026-12-16 mining round (`ddra-bench cases mine`, same screens as the earlier rounds):
   a merged Dependabot or Renovate PR, npm or yarn v1 lockfile, licence MIT, Apache-2.0, BSD or ISC.
2. Its human fix changed test files (`fix_tests` is not empty), so it has hidden tests (`hidden_tests: true`).
3. `ddra-bench cases validate --suite real --cases <id> --repeat 2` passes it.

Picks with no test change in the fix are recorded in the round's log, but they are not validated and do not count.

## Runner

Read from the `test` script in the bump's `package.json`, as the miner recorded it (`test_script`). The earliest name
in this list that appears in it names the runner: `vitest`, `jest`, `mocha`, `node --test` (node:test). Anything else is
`other` (for example a script that only calls another npm script).

## The split (mechanical)

1. Sort the counting cases by the SHA-256 of their task id (hex, ascending).
2. Only repositories that are not in `benchmarks/real` or `benchmarks/holdout` (cases or rejected entries) can go to
   hold-out 2, and at most one case per repository (the earliest in hash order).
3. For each runner in the order jest, vitest, mocha, node:test: the top 2 such cases in hash order go to
   hold-out 2.
4. Then the next cases in hash order (any runner) go to hold-out 2 until it holds 10.
5. Every other counting case goes to `benchmarks/real/manifest.json`, except a case from a repository that already
   has a hold-out 2 case: that one is left out of both sets (and listed as left out), so the two suites share no
   repository.

If a runner has fewer than 2 cases, hold-out 2 has fewer of that runner; the rule is not changed.

## Use

These cases are never used to tune gates. Before the run, nothing beyond case validation is run on them (no gates,
no ablation, no `today` re-check, no grading). Predictions and the frozen gate commit go in
`docs/PREDICTIONS-holdout-2.md` before any run.

## The round (2026-12-16) and the result of the rule

Mining: weekly any-package windows from 2025-07-28 back to 2025-04-15 (page 1; 0 picks), then the per-package
commit search over the built-in package list (page 1 of each query, the 294 queries earlier rounds had not run).
3,933 new PRs screened, 711 reached the per-PR screen, 17 picked. 5 of the 17 had test files in the human fix and
were validated (`--repeat 2`); 3 passed. The other 12 picks changed no test file: recorded, not validated, not
counted. The two that failed: rius-sdk-typescript 246 (head plus hidden tests pass on the bump) and agenthood 1039
(the human fix plus hidden tests still fail).

| Order (SHA-256 of id) | Case | Package | Versions | Runner | Set | Licence |
|---|---|---|---|---|---|---|
| 30f637b8 | mined__Hogwai__FeedSponsorBlock__118 | rollup | 4.64.12 → 4.66.0 | vitest | silent break | MIT |
| 3d8ac8e6 | mined__formcapture__form-backend__351 | express | 4.22.2 → 5.2.1 | jest | trigger | BSD-2-Clause |
| c3993ee4 | mined__epam__mriviewer__295 | redux | 4.1.0 → 5.0.1 | vitest | trigger | Apache-2.0 |

All 3 go to hold-out 2 (fewer than 10 counting cases). By runner: jest 1, vitest 2, mocha 0, node:test 0. No case
goes to `benchmarks/real`, and none is left out.
