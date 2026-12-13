# Third-party code in these records

This run uses the human (upstream) fix as the agent, at $0. Each record's `patch_b64` holds the files that fix edited,
in full, as they were after it. They come from the open-source projects below, at the commit DepBench pins, and remain
under their own licences and copyright (each project's LICENSE file at that commit holds the full notice). They are
kept only so the gates can be re-checked offline.

| Case | Project | Commit | Licence | Files |
|---|---|---|---|---|
| harvard-lil__js-wacz__41 | https://github.com/harvard-lil/js-wacz | `167febc84b61` | MIT | index.js |
| hexojs__hexo-uglify__147 | https://github.com/hexojs/hexo-uglify | `cca9eb7376b0` | MIT | lib/filter-terser.js |
| jo-sm__stylelint_d__185 | https://github.com/jo-sm/stylelint_d | `2716406240b1` | MIT | src/Server.ts |
| jo-sm__stylelint_d__709 | https://github.com/jo-sm/stylelint_d | `892a173fd804` | MIT | src/Server.ts |
| mightyiam__eslint-config-love__2178 | https://github.com/mightyiam/eslint-config-love | `937f0a7f610f` | MIT | src/plugin-usage/eslint.ts |
| sequelize__umzug__428 | https://github.com/sequelize/umzug | `6647a993b981` | MIT | src/umzug.ts |
| typescript-eslint__tslint-to-eslint-config__1192 | https://github.com/typescript-eslint/tslint-to-eslint-config | `ed0781b0633c` | MIT | src/adapters/fsFileSystem.ts, src/cli/main.ts, src/input/findRawConfiguration.ts, src/input/findReportedConfiguration.ts, src/utils.ts |
