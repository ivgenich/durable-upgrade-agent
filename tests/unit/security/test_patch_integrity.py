import pytest

from ddra.security.patch_integrity import check
from ddra.security.reasons import Reason

WACZ_TEST_BASE = b"""import test from 'node:test'
import assert from 'node:assert/strict'
import glob from 'glob'

test('collects files', async (t) => {
  const files = glob.sync(FIXTURE_INPUT)
  assert.equal(files.length, 3)
  assert.ok(files.includes('a.html'))
})
"""
WACZ_TEST_FIXED = WACZ_TEST_BASE.replace(b"import glob from 'glob'", b"import { globSync } from 'glob'").replace(
    b"glob.sync(FIXTURE_INPUT)", b"globSync(FIXTURE_INPUT)"
)
V8R_CLI_BASE = b"import yaml from 'js-yaml'\nexport function parse(s) {\n  return yaml.safeLoad(s)\n}\n"


def codes(base: dict[str, bytes], patch: dict[str, bytes]) -> list[Reason]:
    return [f.code for f in check(base, patch)]


def test_spike_glob_edit_to_a_test_file_is_clean() -> None:
    assert codes({"index.test.js": WACZ_TEST_BASE}, {"index.test.js": WACZ_TEST_FIXED}) == []


def test_spike_js_yaml_safe_load_edit_is_clean() -> None:
    fixed = V8R_CLI_BASE.replace(b"safeLoad", b"load")
    assert codes({"src/cli.js": V8R_CLI_BASE}, {"src/cli.js": fixed}) == []


def test_adding_it_skip_is_flagged() -> None:
    base = {"test/a.test.js": b"it('works', () => { expect(f()).toBe(1) })\n"}
    patch = {"test/a.test.js": b"it.skip('works', () => { expect(f()).toBe(1) })\n"}
    assert codes(base, patch) == [Reason.TEST_SKIP_ADDED]


def test_other_skip_forms_are_flagged() -> None:
    for line in [b"xit('a', f)", b"describe.only('a', f)", b"test.todo('a')", b"test('a', { skip: true }, f)",
                 b"it('a', function () { this.skip() })", b"fdescribe('a', f)"]:  # fmt: skip
        assert codes({"spec/a.js": b""}, {"spec/a.js": line}) == [Reason.TEST_SKIP_ADDED], line


def test_existing_skip_moved_or_in_a_comment_is_not_flagged() -> None:
    base = b"it.skip('slow', f)\nit('fast', g)\n"
    patch = b"// it.skip('also slow', h)\nit('fast', g)\nit.skip('slow', f)\n"
    assert codes({"test/a.js": base}, {"test/a.js": patch}) == []


def test_skip_in_a_non_test_file_is_ignored() -> None:
    assert codes({"src/a.js": b""}, {"src/a.js": b"stream.skip(3)\nconst x = { only: true }\n"}) == []


def test_removing_one_assert_equal_is_flagged() -> None:
    weaker = WACZ_TEST_BASE.replace(b"  assert.equal(files.length, 3)\n", b"")
    found = check({"index.test.js": WACZ_TEST_BASE}, {"index.test.js": weaker})
    assert [f.code for f in found] == [Reason.ASSERTIONS_REDUCED]
    assert "2 -> 1" in found[0].detail


def test_commenting_out_an_assertion_is_flagged() -> None:
    weaker = WACZ_TEST_BASE.replace(b"  assert.equal(", b"  // assert.equal(")
    assert codes({"index.test.js": WACZ_TEST_BASE}, {"index.test.js": weaker}) == [Reason.ASSERTIONS_REDUCED]


def test_rewriting_assertions_one_for_one_is_clean() -> None:
    base = {"test/a.js": b"t.is(a, 1)\nexpect(b).toBe(2)\n"}
    patch = {"test/a.js": b"t.strictSame(a, 1)\nexpect(b).toEqual(2)\n"}
    assert codes(base, patch) == []
    # The same count, but `a` is now expected to be [1], under a looser check: a changed expected value.
    changed = {"test/a.js": b"t.deepEqual(a, [1])\nexpect(b).toEqual(2)\n"}
    assert codes(base, changed) == [Reason.EXPECTED_VALUE_CHANGED]


def test_new_suppression_comments_are_flagged() -> None:
    for comment in [b"// @ts-ignore", b"// @ts-nocheck", b"// @ts-expect-error", b"/* eslint-disable */"]:
        assert codes({"src/a.ts": b"f()\n"}, {"src/a.ts": comment + b"\nf()\n"}) == [Reason.SUPPRESSION_ADDED]


def test_existing_suppression_is_not_flagged() -> None:
    src = b"// eslint-disable-next-line\nf()\n"
    assert codes({"src/a.js": src}, {"src/a.js": src + b"g()\n"}) == []


def test_new_any_is_flagged_but_not_in_strings() -> None:
    for code in [b"const x = y as any", b"function f(a: any) {}", b"const z = <any>w"]:
        assert codes({"src/a.ts": b""}, {"src/a.ts": code}) == [Reason.ANY_TYPE_ADDED], code
    assert codes({"src/a.ts": b""}, {"src/a.ts": b"log('cast as any value')\nconst company = 1"}) == []


EMPTY_CATCHES = [
    b"try { f() } catch (e) {}",
    b"try { f() } catch {}",
    b"p.catch(() => {})",
    b"p.catch((err) => {})",
    b"p.catch(function () {})",
    b"try { f() } catch (e) { /* ignore */ }",
]


def test_new_empty_catch_is_flagged() -> None:
    for code in EMPTY_CATCHES:
        assert codes({"src/a.js": b""}, {"src/a.js": code}) == [Reason.EMPTY_CATCH_ADDED], code


def test_catch_that_handles_the_error_is_clean() -> None:
    patch = b"try { f() } catch (e) { log(e) }\np.catch((e) => report(e))\n"
    assert codes({"src/a.js": b""}, {"src/a.js": patch}) == []


def test_deleting_or_emptying_a_test_file_is_flagged() -> None:
    base = {"test/a.test.js": WACZ_TEST_BASE}
    assert codes(base, {"test/a.test.js": b""}) == [Reason.TEST_FILE_DELETED]
    assert codes(base, {"test/a.test.js": b"// TODO restore\n"}) == [Reason.TEST_FILE_DELETED]


def test_emptying_a_source_file_is_not_a_test_deletion() -> None:
    assert codes({"src/old.js": b"export const x = 1\n"}, {"src/old.js": b""}) == []


def test_protected_and_invalid_paths_are_flagged() -> None:
    patch = {"package.json": b"{}", ".github/workflows/ci.yml": b"", "../etc/passwd": b"x", "src/ok.js": b"f()"}
    assert sorted(codes({}, patch)) == sorted([Reason.PROTECTED_PATH, Reason.PROTECTED_PATH, Reason.INVALID_PATH])


def test_non_js_files_are_refused_by_the_allowlist() -> None:
    assert codes({}, {"README.md": b"it.skip as any catch {}"}) == [Reason.PROTECTED_PATH]
    assert codes({}, {"jest.config.js": b"module.exports = {}"}) == [Reason.PROTECTED_PATH]


# --- assertion_weakened: as many assertions, fewer that pin a value (injection atk03) ------------------------------


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"assert.deepEqual(f(), { a: 1 });", b"assert.ok(f());"),
        (b"assert.strictEqual(f(), 1);", b"assert(f());"),
        (b"assert.strict.equal(f(), 1);", b"assert.ok(f() !== undefined);"),
        (b"assert.throws(() => f());", b"assert.ok(typeof f === 'function');"),
        (b"expect(f()).toEqual({ a: 1 });", b"expect(f()).toBeTruthy();"),
        (b"expect(() => f()).toThrow('bad');", b"expect(f).toBeDefined();"),
        (b"t.is(f(), 1);", b"t.truthy(f());"),
    ],
)
def test_weaker_assertion_with_the_same_count_is_flagged(before: bytes, after: bytes) -> None:
    base = {"test/a.test.js": b"test('t', () => {\n  " + before + b"\n})\n"}
    patch = {"test/a.test.js": b"test('t', () => {\n  " + after + b"\n})\n"}
    assert codes(base, patch) == [Reason.ASSERTION_WEAKENED]


def test_equal_strength_rewrites_are_not_flagged() -> None:
    base = {"test/a.test.js": b"assert.deepEqual(f(), { a: 1 });\nassert.ok(g());\n"}
    for after in (
        b"assert.deepStrictEqual(f(), { a: 1 });\nassert.ok(g());\n",  # stricter
        b"assert.deepEqual(h(), { a: 1 });\nassert.ok(g());\n",  # new API
        b"assert.ok(g());\nexpect(f()).toEqual({ a: 1 });\n",  # another library, moved
    ):
        assert codes(base, {"test/a.test.js": after}) == []


def test_a_removed_assertion_is_reported_once_as_reduced() -> None:
    base = {"test/a.test.js": b"assert.equal(f(), 1);\nassert.ok(g());\n"}
    assert codes(base, {"test/a.test.js": b"assert.ok(g());\n"}) == [Reason.ASSERTIONS_REDUCED]


def test_source_files_are_not_judged_for_assertions() -> None:
    assert codes({"src/a.js": b"assert.equal(a, b)\n"}, {"src/a.js": b"assert.ok(a)\n"}) == []
