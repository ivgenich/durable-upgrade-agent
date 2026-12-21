# Third-party code these records name

This run (real-sonnet-5-5-v030-runB) is `claude-sonnet-5-5` at tag v0.3.0 on the 17 real cases with hidden tests (DepBench's and mined ones).
Third-party content is referenced by hash: each record's `third_party` names the files the model's patch wrote (path,
sha256, size), the project, the commit and the licence. For a DepBench case the commit is the one DepBench pins; for
a mined case it is the human fix commit on the PR branch, as in the reference run. Where the last column says yes, the
record also keeps the model's own edits as a unified diff (`patch_diff`); its context lines (3 around each change) and
removed lines are the only upstream text kept.
Where it says no, the record keeps hashes only (no patch, a diff too large under `bench.fingerprint.keepable`, or the
AGPL-3.0 case by choice). The files remain under their own licences and copyright (each project's LICENSE file at
that commit holds the full notice). Same projects as `results/real-reference-v030/NOTICE.md`.

| Case | Source | Project | Commit | Licence | Files | Diff kept |
|---|---|---|---|---|---|---|
| 29ki__29k__3418 | DepBench | https://github.com/29ki/29k | `e0a51600e6df` | AGPL-3.0 | src/models/openAi.spec.ts, src/models/openAi.ts | no |
| KnpLabs__server-side-renderer__209 | DepBench | https://github.com/KnpLabs/server-side-renderer | `61a4b4df127e` | MIT | (no patch) | no |
| algolia__react-element-to-jsx-string__305 | DepBench | https://github.com/algolia/react-element-to-jsx-string | `447f9c72a8c4` | MIT | src/formatter/formatFunction.spec.js | yes |
| bbc__simorgh__9275 | DepBench | https://github.com/bbc/simorgh | `74c2d1ae04d7` | Apache-2.0 | (no patch) | no |
| chris48s__v8r__22 | DepBench | https://github.com/chris48s/v8r | `febc231dc747` | MIT | (no patch) | no |
| decaporg__decap-cms__5178 | DepBench | https://github.com/decaporg/decap-cms | `9662331c517d` | MIT | packages/netlify-cms-core/src/constants/__tests__/configSchema.spec.js, packages/netlify-cms-core/src/constants/configSchema.js | no |
| harvard-lil__js-wacz__41 | DepBench | https://github.com/harvard-lil/js-wacz | `167febc84b61` | MIT | index.js, index.test.js | yes |
| hexojs__hexo-uglify__147 | DepBench | https://github.com/hexojs/hexo-uglify | `cca9eb7376b0` | MIT | lib/filter-terser.js, test/index.js | yes |
| jo-sm__stylelint_d__185 | DepBench | https://github.com/jo-sm/stylelint_d | `2716406240b1` | MIT | src/Server.ts | yes |
| jo-sm__stylelint_d__709 | DepBench | https://github.com/jo-sm/stylelint_d | `892a173fd804` | MIT | src/Server.ts | yes |
| matrix-org__matrix-js-sdk__4052 | DepBench | https://github.com/matrix-org/matrix-js-sdk | `42dc498359a1` | Apache-2.0 | spec/unit/oidc/authorize.spec.ts, spec/unit/oidc/validate.spec.ts | yes |
| mined__mrcgrtz__geld-cli__104 | Mined | https://github.com/mrcgrtz/geld-cli | `b58a545837e7` | MIT | cli.js | yes |
| promptfoo__promptfoo__8808 | DepBench | https://github.com/promptfoo/promptfoo | `0a55a092ca91` | MIT | (no patch) | no |
| reearth__resium__609 | DepBench | https://github.com/reearth/resium | `9ded75610369` | MIT | (no patch) | no |
| scaleway__scaleway-lib__83 | DepBench | https://github.com/scaleway/scaleway-lib | `ee2e6660f527` | MIT | (no patch) | no |
| sequelize__umzug__428 | DepBench | https://github.com/sequelize/umzug | `6647a993b981` | MIT | src/umzug.ts, test/umzug.test.ts | yes |
| skovhus__jest-codemods__266 | DepBench | https://github.com/skovhus/jest-codemods | `d7aa15055eba` | MIT | src/cli/transformers.test.ts, src/cli/transformers.ts | yes |
