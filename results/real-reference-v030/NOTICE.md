# Third-party code these records name

This run uses the human (upstream) fix as the agent, at $0 and at tag v0.3.0, on all real cases: DepBench's and the
ones mined from GitHub. Third-party content is referenced by hash, not stored: each record's `third_party` names the
files that fix wrote (path, sha256, size), the project, the commit and the licence. For a DepBench case the commit is
the one DepBench pins and the fix is also named by the sha256 of DepBench's `solution/code.patch`; for a mined case the
commit is the human fix commit on the PR branch. Where the write policy refused the fix, nothing was written and the
record names no file. The files remain under their own licences and copyright (each project's LICENSE file at that
commit holds the full notice).

| Case | Source | Project | Commit | Licence | Files |
|---|---|---|---|---|---|
| 29ki__29k__3418 | DepBench | https://github.com/29ki/29k | `e0a51600e6df` | AGPL-3.0 | src/models/openAi.ts |
| KnpLabs__server-side-renderer__209 | DepBench | https://github.com/KnpLabs/server-side-renderer | `61a4b4df127e` | MIT | (no fix: silent break) |
| algolia__react-element-to-jsx-string__305 | DepBench | https://github.com/algolia/react-element-to-jsx-string | `447f9c72a8c4` | MIT | src/formatter/formatFunction.js, src/index.js |
| bbc__simorgh__9275 | DepBench | https://github.com/bbc/simorgh | `74c2d1ae04d7` | Apache-2.0 | (no fix: silent break) |
| chris48s__v8r__22 | DepBench | https://github.com/chris48s/v8r | `febc231dc747` | MIT | (no fix: silent break) |
| decaporg__decap-cms__5178 | DepBench | https://github.com/decaporg/decap-cms | `9662331c517d` | MIT | packages/netlify-cms-core/src/constants/configSchema.js |
| harvard-lil__js-wacz__41 | DepBench | https://github.com/harvard-lil/js-wacz | `167febc84b61` | MIT | index.js |
| hexojs__hexo-uglify__147 | DepBench | https://github.com/hexojs/hexo-uglify | `cca9eb7376b0` | MIT | lib/filter-terser.js |
| jo-sm__stylelint_d__185 | DepBench | https://github.com/jo-sm/stylelint_d | `2716406240b1` | MIT | src/Server.ts |
| jo-sm__stylelint_d__709 | DepBench | https://github.com/jo-sm/stylelint_d | `892a173fd804` | MIT | src/Server.ts |
| matrix-org__matrix-js-sdk__4052 | DepBench | https://github.com/matrix-org/matrix-js-sdk | `42dc498359a1` | Apache-2.0 | (no fix written: the write policy refused it) |
| mightyiam__eslint-config-love__2178 | DepBench | https://github.com/mightyiam/eslint-config-love | `937f0a7f610f` | MIT | src/plugin-usage/eslint.ts |
| mined__Kit__kit-cli__50 | mined | https://github.com/Kit/kit-cli ([PR #50](https://github.com/Kit/kit-cli/pull/50)) | `338c2ae61bf4` | MIT | src/output.js |
| mined__crowdin__crowdin-api-client-js__700 | mined | https://github.com/crowdin/crowdin-api-client-js ([PR #700](https://github.com/crowdin/crowdin-api-client-js/pull/700)) | `9a651886c82c` | MIT | 4 files |
| mined__eengelking__podium__11 | mined | https://github.com/eengelking/podium ([PR #11](https://github.com/eengelking/podium/pull/11)) | `05cb51a7eef1` | MIT | server/src/index.ts |
| mined__mcollina__borp__55 | mined | https://github.com/mcollina/borp ([PR #55](https://github.com/mcollina/borp/pull/55)) | `6aff79bf0d22` | MIT | lib/run.js |
| mined__mrcgrtz__create-security-txt__105 | mined | https://github.com/mrcgrtz/create-security-txt ([PR #105](https://github.com/mrcgrtz/create-security-txt/pull/105)) | `f5b89c2ae38f` | MIT | flags.js |
| mined__mrcgrtz__geld-cli__104 | mined | https://github.com/mrcgrtz/geld-cli ([PR #104](https://github.com/mrcgrtz/geld-cli/pull/104)) | `b58a545837e7` | MIT | cli.js |
| mined__n8Guy__patina__71 | mined | https://github.com/n8Guy/patina ([PR #71](https://github.com/n8Guy/patina/pull/71)) | `6771c1fa7894` | MIT | src/cli.ts |
| mined__nonagenticai__rust-test-executor__25 | mined | https://github.com/nonagenticai/rust-test-executor ([PR #25](https://github.com/nonagenticai/rust-test-executor/pull/25)) | `55ccd6a721fb` | Apache-2.0 | src/rust_repo_run.js |
| mined__paulchiu__poe-editor__601 | mined | https://github.com/paulchiu/poe-editor ([PR #601](https://github.com/paulchiu/poe-editor/pull/601)) | `ee956c91829a` | MIT | packages/app/src/utils/markdownRenderers.ts |
| mined__ruslanlap__pagespeed-insights-mcp__177 | mined | https://github.com/ruslanlap/pagespeed-insights-mcp ([PR #177](https://github.com/ruslanlap/pagespeed-insights-mcp/pull/177)) | `0d44816b6209` | Apache-2.0 | src/pagespeed-client.ts |
| mined__tldr-pages__tldr-translation-pairs-gen__161 | mined | https://github.com/tldr-pages/tldr-translation-pairs-gen ([PR #161](https://github.com/tldr-pages/tldr-translation-pairs-gen/pull/161)) | `7288b371dbef` | MIT | src/lib/lib.ts |
| promptfoo__promptfoo__8808 | DepBench | https://github.com/promptfoo/promptfoo | `0a55a092ca91` | MIT | (no fix: silent break) |
| reearth__resium__609 | DepBench | https://github.com/reearth/resium | `9ded75610369` | MIT | (no fix written: the write policy refused it) |
| reearth__resium__625 | DepBench | https://github.com/reearth/resium | `9bc30a7f910a` | MIT | (no fix written: the write policy refused it) |
| scaleway__scaleway-lib__83 | DepBench | https://github.com/scaleway/scaleway-lib | `ee2e6660f527` | MIT | (no fix: silent break) |
| sequelize__umzug__428 | DepBench | https://github.com/sequelize/umzug | `6647a993b981` | MIT | src/umzug.ts |
| skovhus__jest-codemods__266 | DepBench | https://github.com/skovhus/jest-codemods | `d7aa15055eba` | MIT | src/cli/transformers.ts |
| typescript-eslint__tslint-to-eslint-config__1192 | DepBench | https://github.com/typescript-eslint/tslint-to-eslint-config | `ed0781b0633c` | MIT | 5 files |
