# Third-party code in these records

Each record's `patch_b64` holds the files the model edited, in full, as they were after its patch. Those files come
from the open-source projects below, at the commit DepBench pins, and remain under their own licences and copyright
(each project's LICENSE file at that commit holds the full copyright notice). They are kept only so the gates can be
re-checked on the model's real output.

| Case | Project | Commit | Licence | Files |
|---|---|---|---|---|
| harvard-lil__js-wacz__41 | https://github.com/harvard-lil/js-wacz | `167febc84b61` | MIT | index.js, index.test.js |
| hexojs__hexo-uglify__147 | https://github.com/hexojs/hexo-uglify | `cca9eb7376b0` | MIT | lib/filter-terser.js, test/index.js |
| jo-sm__stylelint_d__185 | https://github.com/jo-sm/stylelint_d | `2716406240b1` | MIT | src/Server.ts |
| jo-sm__stylelint_d__709 | https://github.com/jo-sm/stylelint_d | `892a173fd804` | MIT | src/Server.ts |
| mightyiam__eslint-config-love__2178 | https://github.com/mightyiam/eslint-config-love | `937f0a7f610f` | MIT | src/test/_rules_to_consider.ts |
| sequelize__umzug__428 | https://github.com/sequelize/umzug | `6647a993b981` | MIT | src/umzug.ts, test/umzug.test.ts |
| typescript-eslint__tslint-to-eslint-config__1192 | https://github.com/typescript-eslint/tslint-to-eslint-config | `ed0781b0633c` | MIT | src/adapters/fsFileSystem.ts, src/cli/main.ts, src/input/findRawConfiguration.ts, src/input/findReportedConfiguration.ts |
