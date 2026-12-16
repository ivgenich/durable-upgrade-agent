# Third-party code these records name

This run (holdout-sonnet-5-5-run1) is `claude-sonnet-5-5` on the 5 hold-out cases mined from GitHub
(`benchmarks/holdout/manifest.json`). Third-party content is referenced by hash: each record's `third_party` names the
files the model's patch wrote (path, sha256, size), the project, the human fix commit on the PR branch and the licence.
Where the last column says yes, the record also keeps the model's own edits as a unified diff (`patch_diff`); its
context lines (3 around each change) and removed lines are the only upstream text kept. The files remain under their
own licences and copyright (each project's LICENSE file at that commit holds the full notice).

| Case | Source | Project | Commit | Licence | Files | Diff kept |
|---|---|---|---|---|---|---|
| mined__adoptium__adoptium.net__1449 | Mined | https://github.com/adoptium/adoptium.net | `70ba7624b5ba` | Apache-2.0 | src/components/News/ShareButton/index.tsx | yes |
| mined__cucumber__cucumber-js__2597 | Mined | https://github.com/cucumber/cucumber-js | `efa6fac7d90b` | MIT | compatibility/features/attachments/attachments.ts | yes |
| mined__JustinBeckwith__gcx__361 | Mined | https://github.com/JustinBeckwith/gcx | `70691159bf30` | MIT | src/index.ts | yes |
| mined__neostandard__neostandard__324 | Mined | https://github.com/neostandard/neostandard | `33f9a0769977` | MIT | lib/resolve-gitignore.js | yes |
| mined__raphaelpor__katt__31 | Mined | https://github.com/raphaelpor/katt | `784fe866f846` | MIT | (no patch) | no |
