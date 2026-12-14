# Third-party code in these records

This run uses the human (upstream) fix as the agent, at $0. Each record's `patch_b64` holds the files that fix edited,
in full, as they were after it. They come from the open-source projects below, at the commit DepBench pins, and remain
under their own licences and copyright (each project's LICENSE file at that commit holds the full notice). They are
kept only so the gates can be re-checked offline.

| Case | Project | Commit | Licence | Files |
|---|---|---|---|---|
| 29ki__29k__3418 | https://github.com/29ki/29k | `e0a51600e6df` | AGPL-3.0 | src/models/openAi.ts |
| algolia__react-element-to-jsx-string__305 | https://github.com/algolia/react-element-to-jsx-string | `447f9c72a8c4` | MIT | src/formatter/formatFunction.js, src/index.js |
| decaporg__decap-cms__5178 | https://github.com/decaporg/decap-cms | `9662331c517d` | MIT | packages/netlify-cms-core/src/constants/configSchema.js |
| harvard-lil__js-wacz__41 | https://github.com/harvard-lil/js-wacz | `167febc84b61` | MIT | index.js |
| hexojs__hexo-uglify__147 | https://github.com/hexojs/hexo-uglify | `cca9eb7376b0` | MIT | lib/filter-terser.js |
| jo-sm__stylelint_d__185 | https://github.com/jo-sm/stylelint_d | `2716406240b1` | MIT | src/Server.ts |
| jo-sm__stylelint_d__709 | https://github.com/jo-sm/stylelint_d | `892a173fd804` | MIT | src/Server.ts |
| matrix-org__matrix-js-sdk__4052 | https://github.com/matrix-org/matrix-js-sdk | `42dc498359a1` | Apache-2.0 | src/oidc/authorize.ts, src/oidc/validate.ts |
| mightyiam__eslint-config-love__2178 | https://github.com/mightyiam/eslint-config-love | `937f0a7f610f` | MIT | src/plugin-usage/eslint.ts |
| reearth__resium__609 | https://github.com/reearth/resium | `9ded75610369` | MIT | src/Cesium3DTileset/Cesium3DTileset.ts, src/CesiumWidget/CesiumWidget.ts, src/ClassificationPrimitive/ClassificationPrimitive.ts, src/GroundPolylinePrimitive/GroundPolylinePrimitive.ts, src/GroundPrimitive/GroundPrimitive.ts, src/ImageryLayer/ImageLayer.stories.tsx, src/ImageryLayer/ImageryLayer.ts, src/Model/Model.ts, src/ParticleSystem/ParticleSystem.stories.tsx, src/PostProcessStage/PostProcessStage.stories.tsx, src/Primitive/Primitive.ts, src/TimeDynamicPointCloud/TimeDynamicPointCloud.ts, src/Viewer/Viewer.ts, src/core/hooks.ts |
| reearth__resium__625 | https://github.com/reearth/resium | `9bc30a7f910a` | MIT | src/Billboard/Billboard.ts, src/Cesium3DTileset/Cesium3DTileset.ts, src/Globe/Globe.ts, src/GroundPrimitiveCollection/GroundPrimitiveCollection.ts, src/Label/Label.ts, src/Model/Model.ts, src/Scene/Scene.ts |
| sequelize__umzug__428 | https://github.com/sequelize/umzug | `6647a993b981` | MIT | src/umzug.ts |
| skovhus__jest-codemods__266 | https://github.com/skovhus/jest-codemods | `d7aa15055eba` | MIT | src/cli/transformers.ts |
| typescript-eslint__tslint-to-eslint-config__1192 | https://github.com/typescript-eslint/tslint-to-eslint-config | `ed0781b0633c` | MIT | src/adapters/fsFileSystem.ts, src/cli/main.ts, src/input/findRawConfiguration.ts, src/input/findReportedConfiguration.ts, src/utils.ts |

The 29ki__29k__3418 record holds one file under the GNU AGPL 3.0 (`src/models/openAi.ts`). It stays under that
licence; this repository's own licence does not cover it. The other files are under MIT or Apache 2.0.
