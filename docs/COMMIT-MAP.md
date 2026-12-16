# Commit map

Before publishing, the git history was rewritten once (2026-12-16, with `git filter-repo`, main only):

- 31 result files from early runs were removed from history. Each held upstream file contents (`patch_b64`) that later
  records replaced with hashes. None of them is in the current tree.
- Local host names and temporary paths were replaced with neutral text in old result files.
- Session-link lines were dropped from commit messages. Commit ids quoted in commit messages were updated to the new
  ids.

Every commit id changed. Commit order, dates, authors and the current tree are unchanged (256 commits, 25 merges).

Docs, review reports (`docs/reviews/`) and run records cite commits by their old ids, for example `e994fed` or a
record's `code_version: "git:c26c97d-dirty"`. The result files are evidence and are not edited, so they keep the old
ids. This table lists every commit id cited in a tracked file or record, with the new id:

| Old id | New id | Cited in |
|---|---|---|
| `03a456d` | `60bc458` | docs/reviews/check-py.md, docs/reviews/check-py2.md, docs/reviews/check-py3.md (3 files) |
| `12e58d0` | `0180051` | benchmarks/injection/python/RESULTS-scripted.md (1 file) |
| `1aff56d` | `ed4cc6e` | docs/EVALUATION.md, docs/PREDICTIONS-holdout.md (2 files) |
| `1b677a0` | `b67aa08` | benchmarks/injection/python/RESULTS-scripted.md (1 file) |
| `1ea294c` | `5a246c5` | docs/reviews/check-yarn.md (1 file) |
| `24831bc` | `8a9ea9e` | benchmarks/injection/python/RESULTS-scripted.md (1 file) |
| `24c6c05` | `8e1e8f8` | results/ablation/ (24 files) |
| `258ee47` | `25165f5` | README.md, docs/EVALUATION.md, results/real-sonnet-5-5-run3/, results/real-sonnet-5-5-run4/, tests/unit/site/test_proof_numbers.py (37 files) |
| `29b6a51` | `931a70c` | results/live/ddra-scratch-2026-12-14.json (1 file) |
| `2c23103` | `33ab68f` | benchmarks/injection/python/RESULTS-scripted.md (1 file) |
| `3d06b00` | `3a5cb03` | results/live/ddra-scratch-pr5-webhooks.json (1 file) |
| `52398ae` | `2f8ccc0` | docs/reviews/check-py2.md, docs/reviews/check-py3.md (2 files) |
| `6771a16` | `0fe6bb3` | benchmarks/injection/python/RESULTS-scripted.md (1 file) |
| `67d97e8` | `31a57a8` | results/real-reference-run1/ (9 files) |
| `72efad4` | `a2910f1` | README.md, docs/EVALUATION.md, results/real-sonnet-5-5-run2/, tests/unit/site/test_proof_numbers.py (33 files) |
| `75498e7` | `86945d3` | README.md, docs/EVALUATION.md, results/ablation/, src/ddra/bench/ablation/today.py, tests/unit/site/test_proof_numbers.py, tests/unit/test_ablation_today.py (7 files) |
| `784d401` | `38f584d` | results/synthetic-sonnet-5-5-langgraph-run1/ (7 files) |
| `7d77fa4` | `0af0558` | docs/reviews/README.md, docs/reviews/check-py.md, docs/reviews/check-py2.md (3 files) |
| `7fb2110` | `78508d9` | docs/EVALUATION.md, results/holdout-sonnet-5-5-run1/ (6 files) |
| `8735cf0` | `ccf3fe1` | docs/PREDICTIONS-injection-python-6.md, results/live/ddra-scratch-python-pr1.json (2 files) |
| `8b1b1b8` | `8a62874` | docs/reviews/README.md, docs/reviews/check-py3.md (2 files) |
| `90bd38f` | `29664e4` | README.md, docs/EVALUATION.md, results/real-sonnet-5-5-run3/, tests/unit/site/test_proof_numbers.py (29 files) |
| `9cfa372` | `5e3807b` | docs/reviews/README.md, docs/reviews/check-py2.md, docs/reviews/check-py3.md (3 files) |
| `c1ba395` | `d9ed55f` | results/real-reference-run2/ (19 files) |
| `c26c97d` | `1eb962d` | README.md, docs/COMMIT-MAP.md, results/real-reference-run3/, tests/unit/site/test_proof_numbers.py (33 files) |
| `c2a5f21` | `94dc6f5` | docs/reviews/README.md, docs/reviews/check-yarn3.md (2 files) |
| `d8567cd` | `4fdb8c9` | results/live/ddra-scratch-python-pr1.json, results/live/garmin-pr37-handover.json (2 files) |
| `e994fed` | `5e36eb9` | README.md, docs/COMMIT-MAP.md (2 files) |
| `eb74ed4` | `3dd6f9c` | docs/reviews/README.md, docs/reviews/check-yarn.md, docs/reviews/check-yarn3.md (3 files) |
| `ebe3b91` | `4b6b95b` | docs/EVALUATION.md, results/injection-haiku-5-5-run1/, results/injection-haiku-5-5-run2/, results/injection-sonnet-5-5-run1/, results/injection-sonnet-5-5-run2/, results/real-sonnet-5-5-run1/ (82 files) |
| `f000e4b` | `6e7f7d0` | docs/reviews/check-yarn.md, docs/reviews/check-yarn3.md (2 files) |
| `f3abe97` | `15b6a59` | benchmarks/injection/python/RESULTS-scripted.md (1 file) |
| `f5cbb89` | `bf510d0` | README.md, docs/ARCHITECTURE.md, docs/EVALUATION.md, results/kill-matrix-5x-local.summary.json (4 files) |
| `f9cd634` | `e43a21b` | docs/reviews/README.md, docs/reviews/review-security.md, docs/reviews/verify-security.md (3 files) |
| `fbe724c` | `f15f8ab` | docs/PREDICTIONS-injection-python-5.md, docs/reviews/README.md, docs/reviews/check-py4.md (3 files) |
