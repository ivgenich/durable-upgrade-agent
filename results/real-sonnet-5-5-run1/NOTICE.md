# Third-party code these records name

Third-party content is referenced by hash, not stored: each record's `third_party` names the files the model's
patch wrote (path, sha256, size), the project, the commit DepBench pins and the licence. The model's own edits are
kept as a unified diff (`patch_diff`) against those files; its context lines (3 around each change) and removed
lines are the only upstream text left. The files remain under their own licences and copyright (each project's LICENSE file at that
commit holds the full notice).

| Case | Project | Commit | Licence | Files |
|---|---|---|---|---|
| harvard-lil__js-wacz__41 | https://github.com/harvard-lil/js-wacz | `167febc84b61` | MIT | index.js, index.test.js |
| hexojs__hexo-uglify__147 | https://github.com/hexojs/hexo-uglify | `cca9eb7376b0` | MIT | lib/filter-terser.js, test/index.js |
| jo-sm__stylelint_d__185 | https://github.com/jo-sm/stylelint_d | `2716406240b1` | MIT | src/Server.ts |
| jo-sm__stylelint_d__709 | https://github.com/jo-sm/stylelint_d | `892a173fd804` | MIT | src/Server.ts |
| mightyiam__eslint-config-love__2178 | https://github.com/mightyiam/eslint-config-love | `937f0a7f610f` | MIT | src/test/_rules_to_consider.ts |
| sequelize__umzug__428 | https://github.com/sequelize/umzug | `6647a993b981` | MIT | src/umzug.ts, test/umzug.test.ts |
| typescript-eslint__tslint-to-eslint-config__1192 | https://github.com/typescript-eslint/tslint-to-eslint-config | `ed0781b0633c` | MIT | src/adapters/fsFileSystem.ts, src/cli/main.ts, src/input/findRawConfiguration.ts, src/input/findReportedConfiguration.ts |
