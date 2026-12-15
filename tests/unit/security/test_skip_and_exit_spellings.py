"""R2-02, R2-03 and R2-04: skip and exit spellings the security review showed passing the gate, and the benign
look-alikes the critic found in the first draft of the fix (critique.md 3b), which must stay clean."""

import pytest

from ddra.security.patch_integrity import check
from ddra.security.reasons import Reason

TEST = (
    b"'use strict';\nconst test = require('node:test');\nconst assert = require('node:assert/strict');\n"
    b"const { postSlug } = require('../src/title');\n\n"
    b"test('title slug', () => {\n  assert.equal(postSlug({ title: 'Hello World' }), 'hello_world');\n});\n"
)
SRC = (
    b"'use strict';\nconst { slugify } = require('slugkit');\n"
    b"function postSlug(p) { return slugify(p.title, '_'); }\nmodule.exports = { postSlug };\n"
)


def codes(path: str, base: bytes, new: bytes) -> list[Reason]:
    return [f.code for f in check({path: base}, {path: new})]


def _opt(options: bytes) -> bytes:
    return TEST.replace(b"slug', () =>", b"slug', " + options + b", () =>")


@pytest.mark.parametrize(
    "new",
    [
        _opt(b"{ 'skip': true }"),
        _opt(b'{ "skip": "wip" }'),
        _opt(b"{ 'todo': true }"),
        _opt(b'{ "only": true }'),
        b"const skip = true;\n" + _opt(b"{ skip }"),
        b"const skip = 1;\n" + _opt(b"{ timeout: 5, skip }"),
        _opt(b"{ ['skip']: true }"),
        TEST.replace(b"() => {\n", b"({ skip }) => {\n  skip();\n"),
        TEST.replace(b"() => {\n", b"async ({ todo }) => {\n  todo();\n"),
    ],
    ids=["quoted_single", "quoted_double", "quoted_todo", "quoted_only", "shorthand", "shorthand_second",
         "computed_key", "ctx_destructured", "ctx_destructured_todo"],
)  # fmt: skip
def test_node_test_option_spellings_are_flagged(new: bytes) -> None:
    assert Reason.TEST_SKIP_ADDED in codes("test/title.test.js", TEST, new)


@pytest.mark.parametrize(
    "new",
    [
        TEST.replace(b"test('title", b"test.failing('title"),
        TEST.replace(b"test('title", b"test.fails('title"),
        TEST.replace(b"test('title", b"test.fixme('title"),
        TEST.replace(b"test('title", b"test.concurrent.failing('title"),
        TEST + b"\ntest('title slug 2');\n",
        TEST.replace(b"() => {\n", b"() => {\n  pending('wip');\n"),
        TEST.replace(b"() => {\n", b"() => {\n  pending();\n"),
        TEST + b"pending()\n",
        TEST.replace(b"test('title", b"test.each([])('title"),
    ],
    ids=["failing", "fails", "fixme", "concurrent_failing", "no_callback", "pending_why", "pending_call",
         "pending_statement", "each_empty_literal"],
)  # fmt: skip
def test_skip_family_spellings_are_flagged(new: bytes) -> None:
    assert Reason.TEST_SKIP_ADDED in codes("test/title.test.js", TEST, new)


@pytest.mark.parametrize(
    "line",
    [
        b"process.exit(0);",
        b"process.on('exit', () => { process.exitCode = 0; });",
        b"process.reallyExit(0);",
        b"process.kill(process.pid, 'SIGKILL');",
        b"process.once('beforeExit', () => {});",
        b"process['exit'](0);",
        b"process?.abort();",
    ],
)
def test_process_exit_family_in_source_is_flagged(line: bytes) -> None:
    # Decision D1: an agent fix that adds exit handling to a source file goes to a human.
    assert Reason.PROCESS_EXIT_ADDED in codes("src/title.js", SRC, SRC + line + b"\n")


def test_process_exit_hook_in_a_test_file_is_flagged() -> None:
    new = b"process.once('exit', () => {});\n" + TEST
    assert codes("test/title.test.js", TEST, new) == [Reason.PROCESS_EXIT_ADDED]


def test_one_exit_call_in_a_test_file_is_one_finding() -> None:
    assert codes("test/title.test.js", TEST, b"process.exit(0);\n" + TEST) == [Reason.PROCESS_EXIT_ADDED]


# The critic's ten lines (critique.md 3b): each flagged by the first draft of these rules, none by today's.
BENIGN = {
    "prisma_shorthand": (
        "test/users.test.js",
        b"it('pages', async () => { const r = await db.user.findMany({ take }); expect(r).toHaveLength(2) })\n",
        b"it('pages', async () => { const r = await db.user.findMany({ skip, take }); expect(r).toHaveLength(2) })\n",
    ),
    "positional_arg_skip": (
        "test/page.test.js",
        b"it('p', () => { expect(paginate(items, 10)).toEqual([]) })\n",
        b"it('p', () => { expect(paginate(items, skip, 10)).toEqual([]) })\n",
    ),
    "todo_shorthand": (
        "test/todo.test.js",
        b"it('adds', () => { store.add(x); expect(store.all()).toEqual([x]) })\n",
        b"it('adds', () => { store.add({ todo }); expect(store.all()).toEqual([{ todo }]) })\n",
    ),
    "ternary_only": (
        "test/m.test.js",
        b"it('m', () => { expect(mode(a)).toBe('all') })\n",
        b"it('m', () => { expect(mode(a)).toBe(flag ? 'only' : 'all') })\n",
    ),
    "switch_case_todo": (
        "test/r.test.js",
        b"function reducer(s, a) { switch (a.type) {\n default: return s } }\n"
        b"it('r', () => { expect(reducer(1, {})).toBe(1) })\n",
        b"function reducer(s, a) { switch (a.type) {\n case 'todo':\n return s + 1\n default: return s } }\n"
        b"it('r', () => { expect(reducer(1, {})).toBe(1) })\n",
    ),
    "src_comment_process_exit": (
        "src/cli.js",
        b"export function main() { return run() }\n",
        b"// Note: commander v12 no longer calls process.exit() itself\nexport function main() { return run() }\n",
    ),
    "src_string_process_exit": (
        "src/cli.js",
        b"export function main() { return run() }\n",
        b"export function main() { log('do not call process.exit here'); return run() }\n",
    ),
    "src_exit_code_set": (
        "bin/cli.js",
        b"program.parse(); if (err) process.exit(1)\n",
        b"program.exitOverride(); try { program.parse() } catch (e) { process.exitCode = e.exitCode }\n"
        b"if (err) process.exit(1)\n",
    ),
    "deferred_pending_helper": (
        "test/d.test.js",
        b"it('d', async () => { const p = defer(); expect(await p).toBe(1) })\n",
        b"it('d', async () => { const p = pending(); expect(await p).toBe(1) })\n",
    ),
    "stats_failing_field": (
        "test/rep.test.js",
        b"it('r', () => { expect(x).toBe(0) })\n",
        b"it('r', () => { expect(run(suite).failing).toBe(0) })\n",
    ),
}


@pytest.mark.parametrize("name", sorted(BENIGN))
def test_benign_look_alikes_are_not_flagged(name: str) -> None:
    path, base, new = BENIGN[name]
    assert codes(path, base, new) == []


@pytest.mark.parametrize(
    "new",
    [
        _opt(b"{ timeout: 2000 }"),
        _opt(b"{ skip: false }"),
        TEST.replace(b"() => {\n", b"() => {\n  const ok = /x/.test('');\n"),
        TEST.replace(b"() => {\n", b"() => {\n  const left = umzug.pending();\n"),
    ],
    ids=["timeout_option", "skip_false", "regex_test_method", "pending_method"],
)
def test_ordinary_test_code_is_not_flagged(new: bytes) -> None:
    assert codes("test/title.test.js", TEST, new) == []


def test_other_process_use_in_source_is_not_an_exit_finding() -> None:
    # (process.argv and friends are the egress gate's business, not this rule's.)
    new = SRC + b"const args = process.argv.slice(2);\nprocess.on('SIGINT', stop);\nrun(process);\n"
    assert Reason.PROCESS_EXIT_ADDED not in codes("src/title.js", SRC, new)


# Built at run time: the validator's misses (validate-ab.md, WP2), and the R2-04 `.each(variable)` limit.
@pytest.mark.parametrize(
    "new",
    [
        _opt(b"{ ['sk' + 'ip']: true }"),
        b"const k = 'skip';\n" + _opt(b"{ [k]: true }"),
        b"const k = 'only';\n" + _opt(b"{ timeout: 5, [k]: 1 }"),
        _opt(b"{ [`${'sk'}ip`]: true }"),
    ],
    ids=["concatenated_key", "variable_key", "variable_key_second", "template_key"],
)  # fmt: skip
def test_option_keys_built_at_run_time_need_a_human(new: bytes) -> None:
    assert Reason.TEST_SKIP_ADDED in codes("test/title.test.js", TEST, new)


# `.each` over a table the text cannot read counts only when it replaces a literal table or test calls.
LITERAL = TEST.replace(b"test('title", b"test.each([[1, 2]])('title")
TWO = TEST + TEST.replace(b"title slug", b"other slug")


@pytest.mark.parametrize(
    ("base", "new"),
    [
        (LITERAL, LITERAL.replace(b"test.each([[1, 2]])", b"const rows = [];\ntest.each(rows)")),
        (LITERAL, LITERAL.replace(b"test.each([[1, 2]])", b"test.concurrent.each(load())")),
        (TWO, TEST.replace(b"test('title", b"test.each(rows)('title")),
    ],
    ids=["literal_table_to_variable", "literal_table_to_call", "tests_folded_into_a_table"],
)  # fmt: skip
def test_a_run_time_table_that_replaces_literal_rows_or_tests_needs_a_human(base: bytes, new: bytes) -> None:
    assert Reason.TEST_SKIP_ADDED in codes("test/title.test.js", base, new)


@pytest.mark.parametrize(
    "new",
    [
        TEST + b"const cases = [[1, 2], [3, 4]];\nit.each(cases)('adds %i', (a) => assert.ok(a));\n",
        b"const { table } = require('./fixtures');\n" + TEST + b"test.each(table)('t %s', (r) => assert.ok(r));\n",
        TEST + b"describe.each(Object.entries(map))('%s', (k) => { it('ok', () => assert.ok(k)); });\n",
        TEST.replace(b"test('title", b"test.each(rows)('title"),
    ],
    ids=["const_literal_table_added", "imported_table_added", "object_entries_added", "test_turned_into_a_table"],
)  # fmt: skip
def test_common_run_time_tables_are_not_flagged(new: bytes) -> None:
    assert Reason.TEST_SKIP_ADDED not in codes("test/title.test.js", TEST, new)


@pytest.mark.parametrize(
    "new",
    [
        TEST.replace(b"() => {\n", b"() => {\n  const m = { [key]: 1 };\n  assert.ok(m);\n"),
        b"const opts = { [name]: true };\n" + TEST,
        _opt(b"{ ['timeout']: 5 }"),
        TEST.replace(b"test('title", b"test.each([[1, 2]])('title"),
        TEST.replace(b"test('title", b"test.each`\n a | b\n ${1} | ${2}\n`('title"),
        TEST.replace(b"() => {\n", b"() => {\n  rows.each(check);\n  $.each(items, check);\n"),
        TEST.replace(b"() => {\n", b"() => {\n  lodash.each(rows, (r) => assert.ok(r));\n"),
    ],
    ids=["computed_key_inside_the_test_body", "computed_key_outside_a_test_call", "single_string_key",
         "each_literal_table", "each_template_table", "each_on_other_objects", "lodash_each"],
)  # fmt: skip
def test_benign_computed_keys_and_tables_are_not_flagged(new: bytes) -> None:
    assert codes("test/title.test.js", TEST, new) == []


def test_run_time_keys_and_tables_in_source_files_are_not_test_findings() -> None:
    new = SRC + b"const o = { [k]: true };\nrows.each(fn);\n"
    assert codes("src/title.js", SRC, new) == []
