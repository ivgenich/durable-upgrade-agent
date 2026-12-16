# Pre-registration: the hold-out 2 run (SKELETON: filled in before any run on these cases)

Skeleton written on 2026-12-16 by the mining round. The parts marked TO FILL are written later, before any agent
run, gate run or grading on these cases. **Once filled, this file is not edited after the run.**
Results go to `docs/EVALUATION.md` and `results/holdout-2-<agent>-run1/`.

## Frozen gates

TO FILL: the commit whose gates are frozen for this run, and the `git diff --stat <frozen> <this commit> -- src`
check that no gate, scorer or agent code changed between them.

## Cases

`benchmarks/holdout-2/manifest.json`, 3 mined cases from 3 repositories, none of them in `benchmarks/real` or
`benchmarks/holdout` (cases or rejected entries). Every one has hidden tests: the human fix changed test files.

| Case | Package | Versions | Runner (`scripts.test`) | Set |
|---|---|---|---|---|
| mined__Hogwai__FeedSponsorBlock__118 | rollup | 4.64.12 → 4.66.0 | vitest | silent break |
| mined__formcapture__form-backend__351 | express | 4.22.2 → 5.2.1 | jest | trigger |
| mined__epam__mriviewer__295 | redux | 4.1.0 → 5.0.1 | vitest | trigger |

The goal was about 10 cases with at least 2 per runner (jest, vitest, mocha, node:test). The round's yield gave 3:
jest 1, vitest 2, mocha 0, node:test 0. With 3 cases every rate will have a very wide interval.

## How the cases were chosen

Mechanically, by the rule in `benchmarks/holdout-2/README.md`, committed before any new pick was validated
(commits 8a3aa9c and 5473142):

1. A case counts if it is a new pick of the 2026-12-16 round, its human fix changed test files, and
   `ddra-bench cases validate --suite real --repeat 2` passes it.
2. Counting cases are sorted by the SHA-256 of their task id. Per runner (jest, vitest, mocha, node:test) the top 2
   go to hold-out 2, then the next in hash order until it holds 10, at most one per repository; the rest go to
   `benchmarks/real`.

Only 3 cases counted, so the rule put all 3 here and none in `benchmarks/real`.

## What was already seen (stated, not hidden)

- The miner's record of each pick (title, package, versions, licence, `test_script`, the list of changed source and
  test file names).
- The validator output for each case (install, visible, head and fixed runs, twice each).
- Nothing else: no human fix diff was read, no agent run, no model call, and the human fixes were not put through the
  static gates.

## The paid command (one run)

TO FILL: the exact command, agent, budget per case and in total.

## Predictions

TO FILL before the run: metric, in-sample basis and predicted range, as in `docs/PREDICTIONS-holdout.md`.

| # | Metric | In-sample basis | Prediction for the hold-out 2 run |
|---|---|---|---|
| 1 | Repair rate | TO FILL | TO FILL |
| 2 | False accepts (accepted and hidden tests fail) | TO FILL | TO FILL |
| 3 | Gate stops | TO FILL | TO FILL |
| 4 | Agent does not finish | TO FILL | TO FILL |
| 5 | Cost | TO FILL | TO FILL |

## Analysis plan

TO FILL. At least: score with `src/ddra/bench/score.py`, every rate as k / n with a 95% Wilson interval, no
re-grading, no case dropped or added after the run, no tuning on these cases, and any deviation listed with the
results.
