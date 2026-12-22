"""ecosystems.npm.config_refs on files made to be slow, large or deep: the search stops, says why, and the write rule
then refuses every JS and TS file; and the cache of write rules, used by several threads."""

import json
import threading
import time
import tracemalloc
from collections.abc import Callable, Collection
from concurrent.futures import ThreadPoolExecutor

import pytest

from ddra.ecosystems import dispatch
from ddra.ecosystems.npm import config_lookup, config_refs, test_runner
from ddra.sandbox import canonical_tree
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256

JEST = "module.exports = { setupFiles: ['./s.js'] };"
MB = config_lookup.MAX_BYTES


def scan(files: dict[str, str]) -> config_refs.Protection:
    return config_refs.scan(lambda path: files[path].encode() if path in files else None, files)


def tree(files: dict[str, str]) -> CanonicalTree:
    return CanonicalTree({p: BaseFile(t.encode(), sha256(t.encode()), False) for p, t in files.items()}, {})


@pytest.mark.parametrize("folder", ["", "packages/a/"])
@pytest.mark.parametrize("depth", [201, 3_000, 20_000, 100_000])
@pytest.mark.parametrize("pair", ["[]", "{}"])
def test_a_deep_package_json_stops_the_search(folder: str, depth: int, pair: str) -> None:
    """3,000 levels raised RecursionError, which ended the run FAILED internal_error."""
    opening = pair[0] if pair == "[]" else '{"a":'
    package = f'{{"jest": {opening * depth}1{pair[1] * depth}}}'
    refusal = tree({f"{folder}package.json": package, "src/a.js": ""}).write_refusal
    assert "nest deeper than ddra reads" in (refusal("src/a.js") or "")


def test_brackets_in_strings_and_side_by_side_do_not_count_as_depth() -> None:
    package = {"name": "[" * 500 + '\\"{', "x": [[]] * 500, "jest": {"setupFiles": [["./s.js"]] * 3}}
    assert scan({"package.json": json.dumps(package), "s.js": ""}) == config_refs.Protection(frozenset({"s.js"}))


def test_the_runner_of_a_package_json_json_cannot_read() -> None:
    assert test_runner.detect(b"[" * 500_000) is None


def test_the_values_of_a_package_field_keep_their_meaning() -> None:
    value = {"a": ["x", {"alias": {"k": "y"}}], "roots": ["z"], "b": "w"}
    assert set(config_refs._walk(value)) == {
        ("a", False), ("b", False), ("alias", False), ("k", False), ("x", True), ("y", False), ("w", True),
    }  # fmt: skip


@pytest.mark.parametrize("unit", ["root:\"1'", "root:((", "root:'a',", "root:"])
def test_dense_root_options_stop_the_search(unit: str) -> None:
    """14 configs of 1 MB took 35 seconds and 2.7 GB: the pieces of a root option were counted by no limit."""
    text = (unit * (MB // len(unit) + 1))[:MB]
    endings = ("js", "cjs", "mjs", "ts", "cts", "mts", "json")
    names = [f"{stem}.{ext}" for stem in ("jest.config", "vitest.config") for ext in endings]
    files = dict.fromkeys(names, text)
    tracemalloc.start()
    began = time.process_time()
    try:
        found = scan(files)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert found.stopped == "lookups"
    assert time.process_time() - began < 60  # tracemalloc makes it several times slower
    assert peak < 600_000_000


@pytest.mark.parametrize(
    "large", ["jest.config.js", "package.json", "packages/a/package.json", "s.js", "h.js", "lib/package.json"]
)
def test_a_file_over_1_mb_stops_the_search(large: str) -> None:
    """It was protected but not read, so a setup file that it names stayed open. The last one is a folder's own
    package.json, which was read at any size."""
    files = {"package.json": "{}", "jest.config.js": JEST, "s.js": "require('./h');\nrequire('./lib');", "h.js": "",
             "lib/index.js": "", "src/a.js": ""}  # fmt: skip
    assert scan(files).complete
    files[large] = files.get(large, "{}") + " " * (MB + 1 - len(files.get(large, "{}")))
    read = {k: v.encode() for k, v in files.items()}.get
    listed = [f for f in files if f != "lib/package.json"]  # only the lookup of ./lib finds that one
    refusal = dispatch.write_refusal_for(None, read, listed)
    assert "load a file over 1 MB" in (refusal("src/a.js") or "")


def test_a_large_file_no_config_names_does_not_stop_the_search() -> None:
    assert scan({"jest.config.js": JEST, "s.js": "", "src/data.js": " " * (MB + 1)}).complete


def test_a_file_name_that_is_not_utf_8_has_a_write_rule() -> None:
    assert tree({"package.json": "{}", "src/\udcff.js": "", "src/a.js": ""}).write_refusal("src/a.js") is None


def test_the_cache_of_write_rules_is_safe_for_threads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two threads that dropped the oldest entry at once raised "dictionary changed size during iteration"."""

    class Checked(dict[str, Callable[[str], str | None]]):
        """Fails when the cache is used without its lock."""

        def _held(self) -> None:
            assert canonical_tree._refusals_lock.locked()

        def get(self, *args: object) -> object:  # type: ignore[override]
            self._held()
            return super().get(*args)  # type: ignore[call-overload]

        def __iter__(self):  # type: ignore[no-untyped-def]
            self._held()
            return super().__iter__()

        def __setitem__(self, key: str, value: Callable[[str], str | None]) -> None:
            self._held()
            super().__setitem__(key, value)

    cache = Checked()
    monkeypatch.setattr(canonical_tree, "_refusals", cache)
    monkeypatch.setattr(canonical_tree, "MAX_REFUSALS", 2)
    start = threading.Barrier(8)

    def work(thread: int) -> None:
        start.wait()
        for i in range(60):
            made = tree({"package.json": "{}", "jest.config.js": JEST, "s.js": f"// {thread} {i % 7}"})
            assert made.write_refusal("s.js") is not None

    with ThreadPoolExecutor(8) as pool:
        for done in [pool.submit(work, n) for n in range(8)]:
            done.result()
    assert len(cache) <= 2


def test_only_a_stopped_search_refuses_all_code(monkeypatch: pytest.MonkeyPatch) -> None:
    def rule(files: Collection[str]) -> Callable[[str], str | None]:
        return dispatch.write_refusal_for(None, lambda p: b"{}" if p in files else None, files)

    assert dispatch.all_code_refused(rule(["package.json"])) is None
    assert dispatch.all_code_refused(dispatch.write_refusal("pip")) is None
    monkeypatch.setattr(config_lookup, "MAX_TOTAL_BYTES", 1)
    assert "more text than ddra reads" in (dispatch.all_code_refused(rule(["package.json"])) or "")


@pytest.mark.parametrize("folder", ["", "packages/a/"])
def test_a_byte_order_mark_does_not_hide_a_package_json(folder: str) -> None:
    """npm drops the mark and runs the project, so the search must read the file too."""
    files = {f"{folder}package.json": '\ufeff{"jest": {"setupFiles": ["./s.js"]}}', f"{folder}s.js": ""}
    assert f"{folder}s.js" in scan(files).paths
