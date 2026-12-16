# Pre-registration: the hold-out run (written before any run on these cases)

Written on 2026-12-16, before any agent run on the hold-out suite. **This file is not edited after the run.**
Results go to `docs/EVALUATION.md` ("The hold-out cases") and `results/holdout-sonnet-5-5-run1/`.

## Frozen gates

The gates are those of commit **1aff56d** (kill matrix 5x on the merged head, workflow version ddra-9). Between
1aff56d and the commit that adds this file, no gate, scorer or agent code changed: the only source changes are the
miner (`src/ddra/bench/real/mined/`, yield screens), the `holdout` suite entry in `run_cli.py` and `cases_cli.py`,
and an optional `archive_sha256` in `manifest.py` for a suite with no DepBench case. Check with
`git diff --stat 1aff56d <this commit> -- src`.

## Cases

`benchmarks/holdout/manifest.json`, 5 mined cases from 5 repositories, none of them in `benchmarks/real` (cases or
rejected entries). Picked by the miner, then kept only if the sandbox validator passed them (`ddra-bench cases
validate --suite holdout --repeat 2`). At most one valid case per repository counts (probot had 2 picks; both were
invalid, so the rule did not bind).

| Case | Package | Versions | Set |
|---|---|---|---|
| mined__adoptium__adoptium.net__1449 | react-share | 5.3.0 → 6.1.0 | trigger |
| mined__JustinBeckwith__gcx__361 | archiver | 7.0.0 → 8.0.0 | trigger |
| mined__raphaelpor__katt__31 | @github/copilot-sdk | 0.1.26 → 0.1.30 | silent break |
| mined__neostandard__neostandard__324 | find-up | 5.0.0 → 8.0.0 | trigger |
| mined__cucumber__cucumber-js__2597 | @cucumber/compatibility-kit | 18.0.3 → 19.0.0 | trigger |

## What was already seen (stated, not hidden)

- The validator output for each case (install, visible, head and fixed runs, with their log tails), and for
  cucumber-js 2597 the human fix diff (it deletes the JPEG and PNG attachment steps that compatibility-kit 19 no
  longer has).
- Nothing else: no agent run, no model call, no model output, and the human fixes were not put through the static
  gates.

## The paid command (one run)

```
uv run ddra-bench run --suite holdout --agent claude-sonnet-5-5 --total-usd 2 --max-usd-per-case 0.5 --out results/holdout-sonnet-5-5-run1
```

One run. A repeat is not added after seeing the result.

## Predictions

The ranges come from the in-sample Sonnet 5.5 runs 2 to 4 on the 30 real cases (`results/real-sonnet-5-5-run2` to
`-run4` and their `.expected.json`; `docs/EVALUATION.md`, "Ablation" and "After the review: today's gates", with
`results/ablation/today-gates.json`). The hold-out has 5 cases (4 trigger, 1 silent break), so every interval will
be wide; the question is whether the results land inside the in-sample ranges, not a new rate.

| # | Metric | In-sample basis | Prediction for the hold-out run |
|---|---|---|---|
| 1 | Repair rate (`score.py`: graded records whose hidden tests pass / graded records) | 20/24, 18/23, 20/23 per run (0.78 to 0.83; Wilson 0.58 to 0.93) | Between 0.58 and 0.93 when 5 are graded: 3, 4 or 5 graded patches pass the hidden tests |
| 2 | False accepts (accepted and hidden tests fail) | Per run 3/15, 4/15, 3/14 at run time (Wilson 0.07 to 0.52); today's gates 7/58 (case bootstrap 0.00 to 0.27) | 0 or 1 false accepts; 2 to 4 patches accepted |
| 3 | Gate stops (a static gate fires and the patch is not accepted) | Today's gates: 0/58 correct model patches stopped by a static gate (0.00 to 0.06); human fixes 4/30 (0.05 to 0.30) | 0 or 1 patches stopped by a static gate, and 0 correct patches stopped by one |
| 4 | Agent does not finish (budget or no clean finish) | 7/90 records (decap-cms 5178, rust-test-executor 25, tldr 161) | 0 or 1 cases |
| 5 | Cost | $1.26 to $1.37 per 30-case run (about $0.04 to $0.05 a case) | Under $0.50 in all; no case stops on its $0.50 cap |

A prediction outside its range is reported as wrong, with the numbers.

## Analysis plan

- Score with the same scorer as the in-sample runs (`src/ddra/bench/score.py`):
  `uv run ddra-bench score results/holdout-sonnet-5-5-run1 --write results/holdout-sonnet-5-5-run1.expected.json`,
  and commit both so CI re-scores the records.
- Every rate as k / n with a 95% Wilson interval (`src/ddra/bench/stats.py`, z = 1.959964).
- Report whatever comes out, per case and in total, against the table above, in `docs/EVALUATION.md`.
- No re-grading: the hidden tests and grading code are as committed here. No case is dropped or added after the run.
- No tuning on these cases: no gate, threshold, prompt or scorer change is made because of their results. A change
  made later is tested on other cases, and these 5 stop being hold-out cases for it.
- Third-party content as in the real runs: records keep file fingerprints and the model's own diff only under
  `bench.fingerprint.keepable`, and the run folder gets a `NOTICE.md` listing every project, commit and licence.
- Any deviation from this plan (budget, an interrupted run resumed into the same folder) is listed with the results.
