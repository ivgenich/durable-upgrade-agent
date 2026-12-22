"""bench.write_rule: the reasons behind each refusal, and the committed count against the records and the docs."""

import json
from pathlib import Path

import pytest

from ddra.bench.cli import main
from ddra.bench.write_rule import refs, report
from ddra.ecosystems.npm import config_refs

ROOT = Path(__file__).parents[2]
FILES = {
    "package.json": json.dumps({"scripts": {"test": "jest -c conf/ci.js"}, "jest": {"setupFiles": ["./pkg.js"]}}),
    "vite.config.ts": "import p from './plugin';\nexport default { build: { lib: { entry: 'src/index.ts' } },\n"
    "  test: { setupFiles: ['test/setup.ts'] } };",
    "conf/ci.js": "module.exports = { globalSetup: './global.js' };",
    "conf/global.js": "",
    "pkg.js": "",
    "plugin.ts": "",
    "test/setup.ts": "import type { T } from './types';\nimport { h } from './helper';\n",
    "test/types.ts": "import '../src/typed';",
    "test/helper.ts": "jest.mock('./mocked');\nexport const e = name.split('.');",
    "test/index.ts": "",
    "test/mocked.ts": "",
    "src/index.ts": "export * from './lib';",
    "src/lib.ts": "",
    "src/typed.ts": "",
    "src/free.ts": "",
}


def read(path: str) -> bytes | None:
    return FILES[path].encode() if path in FILES else None


def test_the_graph_reaches_what_the_rule_protects_and_says_how() -> None:
    found = refs.graph(read, FILES)
    parent = refs.reach(found)
    assert set(parent) == config_refs.protected(read, FILES)
    assert "src/free.ts" not in parent
    assert refs.chain(parent, "src/lib.ts") == ["src/lib.ts", "src/index.ts", "vite.config.ts"]
    assert refs.chain(parent, "conf/global.js") == ["conf/global.js", "conf/ci.js", "package.json"]


@pytest.mark.parametrize(
    ("kind", "freed"),
    [
        (refs.BARE_DOT, {"test/index.ts"}),
        (refs.TYPE_IMPORT, {"test/types.ts", "src/typed.ts"}),
        (refs.BUILD_ENTRY, {"src/index.ts", "src/lib.ts"}),
        (refs.OTHER_STRING, {"test/mocked.ts"}),
    ],
)
def test_leaving_out_a_kind_of_reference(kind: str, freed: set[str]) -> None:
    found = refs.graph(read, FILES)
    assert set(refs.reach(found)) - set(refs.reach(found, {kind})) == freed


def test_steps_count_from_the_config() -> None:
    found = refs.graph(read, FILES)
    assert set(refs.reach(found, steps=1)) == {
        "conf/ci.js", "conf/global.js", "pkg.js", "plugin.ts", "test/setup.ts", "src/index.ts",
    }  # fmt: skip


def committed() -> dict[str, object]:
    data = json.loads((ROOT / report.DEFAULT).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_the_committed_count_matches_the_records() -> None:
    data = committed()
    runs = report.run_part(ROOT)
    assert {c: r["runs"] for c, r in data["cases"].items()} == {c: runs.get(c, {}) for c in data["cases"]}  # type: ignore[attr-defined]
    assert report.totals(data["cases"]) == data["totals"]  # type: ignore[arg-type]


def test_the_table_in_the_docs_is_the_committed_one(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["write-rule", "--root", str(ROOT), "--table"]) == 0
    table = capsys.readouterr().out
    assert table == report.table(committed())
    assert table in (ROOT / "docs/EVALUATION.md").read_text(encoding="utf-8")
