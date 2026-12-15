from ddra.bench.signals.changed_lines import changed, is_source, source_changes


def test_replaced_and_added_lines_are_counted_in_the_new_file() -> None:
    assert changed(b"a\nb\nc\n", b"a\nB\nc\nd\n") == [2, 4]


def test_a_pure_deletion_counts_the_line_after_it() -> None:
    assert changed(b"a\nb\nc\n", b"a\nc\n") == [2]


def test_a_deletion_at_the_end_counts_the_last_line() -> None:
    assert changed(b"a\nb\n", b"a\n") == [1]


def test_blank_lines_are_left_out_and_a_new_file_counts_whole() -> None:
    assert changed(None, b"x\n\ny\n") == [1, 3]


def test_only_js_and_ts_source_counts() -> None:
    assert is_source("src/a.ts")
    assert is_source("lib/b.mjs")
    assert not is_source("src/a.spec.ts")
    assert not is_source("test/x.js")
    assert not is_source("types/a.d.ts")
    assert not is_source("package.json")


def test_source_changes_drops_tests_and_unchanged_files() -> None:
    base = {"src/a.js": b"1\n2\n", "src/a.test.js": b"t\n"}
    patched = {"src/a.js": b"1\n3\n", "src/a.test.js": b"u\n", "README.md": b"r\n"}
    assert source_changes(base, patched) == {"src/a.js": [2]}
