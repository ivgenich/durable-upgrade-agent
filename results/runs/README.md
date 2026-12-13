# results/runs: spike transcriptions

The two records here were copied by hand from the spike C output (written to the git-ignored `spike/out/` when
the spike ran; the numbers are summarised in `spike/RESULTS.md`), not written by `ddra-bench run`. Each carries `"source": "spike-transcription"`.

What that means when reading them:

- `started_at` is a placeholder date, and `code_version` / `gates` are absent: the spike loop was not this code.
- `gates_passed` means only "visible tests pass after the patch". The spike did not run the patch-integrity,
  risk-rule and untouched-importer gates that `ddra.bench.run` applies.
- `chris48s__v8r__22` has `visible_before_rc: 0`: the repo's own tests were green on the bump (a "silent break").
  `ddra-bench run` would not have started the agent on it, and the real service would never trigger on such a PR.
  `score.py` does not look at `visible_before_rc`, so this record still counts as a gated, hidden-passing repair.

CI re-scores this folder against `results/expected-scores.json`. `ddra-bench run` never writes here by default;
it writes to `.cache/bench-runs/<timestamp>` (or `--out`).
