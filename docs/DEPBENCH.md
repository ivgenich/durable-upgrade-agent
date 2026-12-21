# DepBench: where the real cases come from

19 of the 30 real cases come from DepBench, a benchmark of real dependency-upgrade breakages. This file names the
source, the pinned versions, the licence terms and how to fetch it. Checked on the web on 2026-12-15.

## Source

| What | Value |
|---|---|
| Paper | Zijian Luo, Runzhi He, Pengfei Gao, Yu Kang, Zeqi Lin, Minghua Ma, Qingwei Lin, Saravan Rajmohan, Yongqiang Tian. "Update from Hell: Can Coding Agents Survive Hidden Breakage in Dependency Upgrades?" [arXiv:2608.30300](https://arxiv.org/abs/2608.30300), 2026. |
| Helper repository | [Jacksadventure/DepBench](https://github.com/Jacksadventure/DepBench), commit [`30033c20384c557456bdca7b59f6947ad16c384c`](https://github.com/Jacksadventure/DepBench/tree/30033c20384c557456bdca7b59f6947ad16c384c) (2026-11-23). The paper links this repository. |
| Dataset | Hugging Face [`Depbench/build_from_source`](https://huggingface.co/datasets/Depbench/build_from_source/tree/3eef955c222baa310ef039153755ec9d7cdb03f3), revision `3eef955c222baa310ef039153755ec9d7cdb03f3` |
| Archive | `depbench-main-source-build201.tar.gz`, about 8.5 MB, 201 tasks |
| SHA-256 | `00f641612d40e4d5fe9550a7f8eaee945277afb5a20bebab42028140d20b658d` |

The helper repository's `MANIFEST.json` pins the same revision and the same SHA-256. The paper reports 203 tasks;
the archive has 201, because DepBench leaves out two tasks whose repository terms "do not provide a clear basis for direct
redistribution" (`databricks/cli` and `nearform/brokeneck`, listed in its README). Neither is used here.

Another paper, arXiv:2607.17957, also uses the name DepBench. It is a different benchmark and is not the one used
here.

Citation:

```bibtex
@misc{luo2026depbench,
  title         = {Update from Hell: Can Coding Agents Survive Hidden Breakage in Dependency Upgrades?},
  author        = {Zijian Luo and Runzhi He and Pengfei Gao and Yu Kang and Zeqi Lin and Minghua Ma and
                   Qingwei Lin and Saravan Rajmohan and Yongqiang Tian},
  year          = {2026},
  eprint        = {2608.30300},
  archivePrefix = {arXiv}
}
```

## Fetch

```
uv run ddra-bench cases fetch
```

It downloads the archive at the pinned revision to `.cache/depbench/archive/ds.tar.gz` (or under `DDRA_WORK_DIR`),
checks its SHA-256 against `archive_sha256` in `benchmarks/real/manifest.json`, and only then extracts it to
`.cache/depbench/dataset/dataset/`, where the real suite looks for it. A file with the wrong hash is deleted and
nothing is extracted. `--archive PATH` uses a local copy instead of downloading; it is checked the same way.

`DDRA_DEPBENCH_DIR` can point at a folder you extracted yourself. That folder is not hash-checked.

The same steps by hand:

```
mkdir -p .cache/depbench/archive .cache/depbench/dataset
curl -fL -o .cache/depbench/archive/ds.tar.gz \
  https://huggingface.co/datasets/Depbench/build_from_source/resolve/3eef955c222baa310ef039153755ec9d7cdb03f3/depbench-main-source-build201.tar.gz
echo "00f641612d40e4d5fe9550a7f8eaee945277afb5a20bebab42028140d20b658d  .cache/depbench/archive/ds.tar.gz" | shasum -a 256 -c
tar -xzf .cache/depbench/archive/ds.tar.gz -C .cache/depbench/dataset
```

## Licence terms

- DepBench's own helper code and docs are MIT (Microsoft copyright).
- The tasks, source excerpts and patches come from third-party repositories and are **not** relicensed under MIT.
  Each keeps its upstream licence. DepBench asks users to check each source repository's licence before they
  redistribute or use a task, an excerpt, a patch or a derived artifact. Its per-task table is
  `analysis/task_repository_metadata.csv` in the helper repository.
- The Hugging Face dataset card lists the licence as "other" and gives no further text.

This repository does not vendor DepBench tasks. It stores task ids, commit SHAs and small expected properties in
`benchmarks/real/manifest.json`. Run records name upstream files by path and hash. The paid runs also keep the
model's own edits as unified diffs, and their context lines (3 around each change) and removed lines are the only upstream text kept.
The AGPL-3.0 case (`29ki__29k__3418`) and decap-cms 5178 keep hashes only, with no diff.
Each real run folder has a `NOTICE.md` that lists every project, commit and licence it names:
`results/real-reference-run1`, `-run2`, `-run3`, `results/real-sonnet-5-5-run1` to `-run4`, and the clean reruns
`results/real-reference-v030` and `results/real-sonnet-5-5-v030-runA` to `-runC`. The notices of the model runs from
run 2 on also say which records keep a diff.

The 19 DepBench tasks used here, with the licence DepBench's table gives for each (it matches the `license` field in
our manifest):

| Licence | Tasks |
|---|---|
| MIT (16) | harvard-lil__js-wacz__41, jo-sm__stylelint_d__709, jo-sm__stylelint_d__185, hexojs__hexo-uglify__147, chris48s__v8r__22, promptfoo__promptfoo__8808, sequelize__umzug__428, typescript-eslint__tslint-to-eslint-config__1192, mightyiam__eslint-config-love__2178, algolia__react-element-to-jsx-string__305, KnpLabs__server-side-renderer__209, reearth__resium__609, reearth__resium__625, scaleway__scaleway-lib__83, skovhus__jest-codemods__266, decaporg__decap-cms__5178 |
| Apache-2.0 (2) | bbc__simorgh__9275, matrix-org__matrix-js-sdk__4052 |
| AGPL-3.0 (1) | 29ki__29k__3418 |

None of the 19 is among the 9 DepBench tasks it marks as source-available or custom terms.

## Training-data leakage

The real cases (DepBench and mined) are public pull requests whose human fix predates the model, so the model may have
seen them in training, which would push the repair rate up and false accepts down; this is not measured.
