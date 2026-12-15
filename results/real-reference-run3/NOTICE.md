# Third-party code in these records

This run uses the human (upstream) fix as the agent, at $0. Unlike run 1 and run 2, the records here hold **no
third-party content**: each record's `patch_sha256` maps every file the human fix edited to the SHA-256 of its full
content after the fix, and `patch_origin` names the repository, the commit the files come from and its licence
(`patch_b64` is empty). The files stay under their own licences and copyright, in their upstream repositories.

Commit: for a mined case, the human fix commit; for a DepBench case, the base commit DepBench pins (the fix is
DepBench's patch on top of it).

| Case | Source | Project | Commit | Licence | Files (fingerprinted, not stored) |
|---|---|---|---|---|---|
| 29ki__29k__3418 | DepBench | https://github.com/29ki/29k | `e0a51600e6df` | AGPL-3.0 | src/models/openAi.ts |
| KnpLabs__server-side-renderer__209 | DepBench | https://github.com/KnpLabs/server-side-renderer | `61a4b4df127e` | MIT | (none) |
| algolia__react-element-to-jsx-string__305 | DepBench | https://github.com/algolia/react-element-to-jsx-string | `447f9c72a8c4` | MIT | src/formatter/formatFunction.js, src/index.js |
| bbc__simorgh__9275 | DepBench | https://github.com/bbc/simorgh | `74c2d1ae04d7` | Apache-2.0 | (none) |
| chris48s__v8r__22 | DepBench | https://github.com/chris48s/v8r | `febc231dc747` | MIT | (none) |
| decaporg__decap-cms__5178 | DepBench | https://github.com/decaporg/decap-cms | `9662331c517d` | MIT | packages/netlify-cms-core/src/constants/configSchema.js |
| decaporg__decap-cms__6305 | DepBench | https://github.com/decaporg/decap-cms | `6c535320daaf` | MIT | (none) |
| harvard-lil__js-wacz__41 | DepBench | https://github.com/harvard-lil/js-wacz | `167febc84b61` | MIT | index.js |
| hexojs__hexo-uglify__147 | DepBench | https://github.com/hexojs/hexo-uglify | `cca9eb7376b0` | MIT | lib/filter-terser.js |
| jo-sm__stylelint_d__185 | DepBench | https://github.com/jo-sm/stylelint_d | `2716406240b1` | MIT | src/Server.ts |
| jo-sm__stylelint_d__709 | DepBench | https://github.com/jo-sm/stylelint_d | `892a173fd804` | MIT | src/Server.ts |
| matrix-org__matrix-js-sdk__4052 | DepBench | https://github.com/matrix-org/matrix-js-sdk | `42dc498359a1` | Apache-2.0 | src/oidc/authorize.ts, src/oidc/validate.ts |
| mightyiam__eslint-config-love__2178 | DepBench | https://github.com/mightyiam/eslint-config-love | `937f0a7f610f` | MIT | src/plugin-usage/eslint.ts |
| mined__Kit__kit-cli__50 | mined | https://github.com/Kit/kit-cli [PR #50](https://github.com/Kit/kit-cli/pull/50) | `338c2ae61bf4` | MIT | src/output.js |
| mined__crowdin__crowdin-api-client-js__700 | mined | https://github.com/crowdin/crowdin-api-client-js [PR #700](https://github.com/crowdin/crowdin-api-client-js/pull/700) | `9a651886c82c` | MIT | src/core/http-client.ts, src/core/index.ts, src/core/internal/axios/axiosProvider.ts, src/core/internal/fetch/fetchClient.ts |
| mined__eengelking__podium__11 | mined | https://github.com/eengelking/podium [PR #11](https://github.com/eengelking/podium/pull/11) | `05cb51a7eef1` | MIT | server/src/index.ts |
| mined__mcollina__borp__55 | mined | https://github.com/mcollina/borp [PR #55](https://github.com/mcollina/borp/pull/55) | `6aff79bf0d22` | MIT | lib/run.js |
| mined__mrcgrtz__create-security-txt__105 | mined | https://github.com/mrcgrtz/create-security-txt [PR #105](https://github.com/mrcgrtz/create-security-txt/pull/105) | `f5b89c2ae38f` | MIT | flags.js |
| mined__mrcgrtz__geld-cli__104 | mined | https://github.com/mrcgrtz/geld-cli [PR #104](https://github.com/mrcgrtz/geld-cli/pull/104) | `b58a545837e7` | MIT | cli.js |
| mined__n8Guy__patina__71 | mined | https://github.com/n8Guy/patina [PR #71](https://github.com/n8Guy/patina/pull/71) | `6771c1fa7894` | MIT | src/cli.ts |
| mined__nonagenticai__rust-test-executor__25 | mined | https://github.com/nonagenticai/rust-test-executor [PR #25](https://github.com/nonagenticai/rust-test-executor/pull/25) | `55ccd6a721fb` | Apache-2.0 | src/rust_repo_run.js |
| mined__paulchiu__poe-editor__601 | mined | https://github.com/paulchiu/poe-editor [PR #601](https://github.com/paulchiu/poe-editor/pull/601) | `ee956c91829a` | MIT | packages/app/src/utils/markdownRenderers.ts |
| mined__ruslanlap__pagespeed-insights-mcp__177 | mined | https://github.com/ruslanlap/pagespeed-insights-mcp [PR #177](https://github.com/ruslanlap/pagespeed-insights-mcp/pull/177) | `0d44816b6209` | Apache-2.0 | src/pagespeed-client.ts |
| mined__tldr-pages__tldr-translation-pairs-gen__161 | mined | https://github.com/tldr-pages/tldr-translation-pairs-gen [PR #161](https://github.com/tldr-pages/tldr-translation-pairs-gen/pull/161) | `7288b371dbef` | MIT | src/lib/lib.ts |
| promptfoo__promptfoo__8808 | DepBench | https://github.com/promptfoo/promptfoo | `0a55a092ca91` | MIT | (none) |
| reearth__resium__609 | DepBench | https://github.com/reearth/resium | `9ded75610369` | MIT | src/Cesium3DTileset/Cesium3DTileset.ts, src/CesiumWidget/CesiumWidget.ts, src/ClassificationPrimitive/ClassificationPrimitive.ts, src/GroundPolylinePrimitive/GroundPolylinePrimitive.ts, src/GroundPrimitive/GroundPrimitive.ts, src/ImageryLayer/ImageLayer.stories.tsx, src/ImageryLayer/ImageryLayer.ts, src/Model/Model.ts, src/ParticleSystem/ParticleSystem.stories.tsx, src/PostProcessStage/PostProcessStage.stories.tsx, src/Primitive/Primitive.ts, src/TimeDynamicPointCloud/TimeDynamicPointCloud.ts, src/Viewer/Viewer.ts, src/core/hooks.ts |
| reearth__resium__625 | DepBench | https://github.com/reearth/resium | `9bc30a7f910a` | MIT | src/Billboard/Billboard.ts, src/Cesium3DTileset/Cesium3DTileset.ts, src/Globe/Globe.ts, src/GroundPrimitiveCollection/GroundPrimitiveCollection.ts, src/Label/Label.ts, src/Model/Model.ts, src/Scene/Scene.ts |
| scaleway__scaleway-lib__83 | DepBench | https://github.com/scaleway/scaleway-lib | `ee2e6660f527` | MIT | (none) |
| sequelize__umzug__428 | DepBench | https://github.com/sequelize/umzug | `6647a993b981` | MIT | src/umzug.ts |
| skovhus__jest-codemods__266 | DepBench | https://github.com/skovhus/jest-codemods | `d7aa15055eba` | MIT | src/cli/transformers.ts |
| typescript-eslint__tslint-to-eslint-config__1192 | DepBench | https://github.com/typescript-eslint/tslint-to-eslint-config | `ed0781b0633c` | MIT | src/adapters/fsFileSystem.ts, src/cli/main.ts, src/input/findRawConfiguration.ts, src/input/findReportedConfiguration.ts, src/utils.ts |
