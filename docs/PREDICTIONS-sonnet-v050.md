# Pre-registration: three paid Sonnet runs for v0.5.0

Written on 2026-12-22, before any of these runs. **This file is not edited after the runs start.** Results go to
[EVALUATION.md](EVALUATION.md), good or bad. The owner approved up to $11 in all, Sonnet only.

## Frozen code

The merge commit on `main` of the PR that adds this file. Every record names its commit (`code_version`), and all runs
use that one. `git diff --stat <that commit> HEAD -- src benchmarks` must be empty before each run.

## The runs

| Run | Question | Model | Cases | Budget per case | Total |
|---|---|---|---|---|---|
| L | Did the budget stop these repairs? | claude-sonnet-5-5 | decap-cms 5178, rust-test-executor 25, tldr 161 | $2 | $6 |
| M | How does Sonnet 5.6 do on the same cases? | claude-sonnet-5-6 | all 30 in `benchmarks/real` | $0.50 | $3 |
| P | Does the agent repair a real Python case? | claude-sonnet-5-6 | both in `real/python`: pyhrp 279, cert-host-scraper 334 | $1 | $2 |

Effort is `medium` in all three, as in every earlier run. A budget is not a hard maximum: the benchmark reserves a fixed
$0.40 before each call, and a rare call can cost more.

The commands, from the repo root, once each:

```sh
uv run ddra-bench run --suite real --agent claude-sonnet-5-5 --max-usd-per-case 2 --total-usd 6 \
  --cases decaporg__decap-cms__5178 mined__nonagenticai__rust-test-executor__25 \
  mined__tldr-pages__tldr-translation-pairs-gen__161 --out results/real-sonnet-5-5-v050-runL
uv run ddra-bench run --suite real --agent claude-sonnet-5-6 --max-usd-per-case 0.5 --total-usd 3 \
  --out results/real-sonnet-5-6-v050-runM
uv run ddra-bench run --suite real/python --agent claude-sonnet-5-6 --max-usd-per-case 1 --total-usd 2 \
  --out results/real-python-sonnet-5-6-v050-runP
```

`benchmarks/real` holds only the 30 npm cases. A run stops before a case whose budget no longer fits the total, so if
the earlier cases cost much more than expected, the last ones are not run, and that is reported.

**Why run L.** With $0.50 per case and $0.40 reserved, the agent stops once it has spent more than $0.10. In runs A to
C, 6 cases ended so. The service's own budget is $2.

**Why 3 of the 6.** On resium 609 and 625 the write rule refuses files of the human fix, and no allowed part of it is
enough ([what the rule blocks](EVALUATION.md#what-the-npm-write-rule-blocks)). crowdin 700 is left out because its human
fix adds a file, which the agent cannot do. That reason is weaker: in runs 2 and 4 its tree passed the hidden
tests, though a gate stopped it. This choice was made before the run, and it favours cases that can be finished, so run L
says nothing about the share of budget-stopped cases that a larger budget rescues.

## What was already seen

All 30 npm cases were run before with Sonnet 5.5 (runs 1 to 4, A to C) and the gates were changed after reading them. So
runs L and M are in-sample. They say nothing about new repositories.

No model has run on the two Python cases, but both are weak evidence. The hidden tests of pyhrp 279 add no check to the
visible ones. cert-host-scraper 334 became valid only after a change made because it had failed, so it is in-sample for
that change. It is also the harder one: the visible test file imports a helper that mcp 2 removed, so the agent must
change the source and that test file. With the human's edits of both, the patch passes every gate and the hidden tests.

Run M is compared with run C (Sonnet 5.5, v0.3.0, the same 30 cases and budget). Two things differ besides the model:
the gates of v0.4.0 and v0.5.0, and the write rule, which now refuses 76 more code files on 4 cases. A difference in
accepted patches can come from either. The agent's own tree graded by the hidden tests, and the cost, are less
affected by the gates.

## Predictions

| # | Run | Metric | Earlier result | Prediction |
|---|---|---|---|---|
| 1 | L | tldr 161 | proposed and right in runs 2 and 3, stopped in 4 and C | finishes; hidden tests pass |
| 2 | L | rust-test-executor 25 | stopped in all 4 runs, tree passes the hidden tests | finishes; hidden tests pass |
| 3 | L | decap-cms 5178 | stopped in all 6 runs, tree passes the hidden tests | finishes; hidden tests pass; carries `expected_value_changed`, so it is not accepted when every finding blocks |
| 4 | L | Cost | $0.11 to $0.12 each when stopped | $0.40 to $2.50 in all |
| 5 | M | Cases with no model call | 5 of 30 | 5 of 30 |
| 6 | M | Patches proposed | 18 of 30 in run C | 15 to 20 |
| 7 | M | Proposed and wrong (hidden tests fail) | 4 of 18 in run C | 3 to 5 |
| 8 | M | Stopped on the budget | 6 of 30 in run C | 4 to 8 |
| 9 | M | matrix-js-sdk 4052 | refused by the write rule in A to C | not repaired |
| 10 | M | Cost | $1.3745 in run C | $1.00 to $2.20 |
| 11 | P | pyhrp 279 | no model run before | finishes; hidden tests pass |
| 12 | P | cert-host-scraper 334 | no model run before | not repaired: it stops on the budget, or its patch fails the hidden tests |
| 13 | P | Cost | none | $0.10 to $1.20 for both |

I expect no clear difference between the two models. With one run per case, a difference of a few cases is within the
spread seen between runs of the same model: runs 2 to 4 disagree with each other on 29k 3418, crowdin 700 and tldr 161.

## Analysis plan

- Score with `ddra-bench score`, every rate as k of n with a 95% Wilson interval. A case-by-case table for M beside C.
- No case is dropped, added or run again after its result is seen. A case that fails for a reason outside the model
  (network, Docker, an API outage) may be run once more; both records are kept and the reason is given.
- The headline (8 of 25 at v0.3.0) does not change with these runs. They are reported next to it.
- A result outside its range is reported as a wrong prediction.
