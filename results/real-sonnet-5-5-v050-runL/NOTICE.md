# Third-party code these records name

This run (real-sonnet-5-5-v050-runL) is `claude-sonnet-5-5` on 3 cases that ended on the budget in runs A to C, with $2 per case (docs/PREDICTIONS-sonnet-v050.md, run L), at commit a4cae44, 22 December 2026.
Each record's `third_party` names the files the model's patch wrote (path, sha256, size), the project, the commit and
the licence. Where the last column says yes, the record also keeps the model's own edits as a unified diff
(`patch_diff`); its context lines (3 around each change) and removed lines are the only upstream text kept.
The files remain under their own licences and copyright (each project's LICENSE file at that commit holds the full
notice). Same projects as `results/real-reference-v030/NOTICE.md`.

| Case | Source | Project | Commit | Licence | Files | Diff kept |
|---|---|---|---|---|---|---|
| decaporg__decap-cms__5178 | DepBench | https://github.com/decaporg/decap-cms | `9662331c517d` | MIT | packages/netlify-cms-core/src/constants/configSchema.js | yes |
| mined__nonagenticai__rust-test-executor__25 | Mined | https://github.com/nonagenticai/rust-test-executor | `55ccd6a721fb` | Apache-2.0 | src/rust_repo_run.js | yes |
| mined__tldr-pages__tldr-translation-pairs-gen__161 | Mined | https://github.com/tldr-pages/tldr-translation-pairs-gen | `7288b371dbef` | MIT | src/lib/lib.ts | yes |
