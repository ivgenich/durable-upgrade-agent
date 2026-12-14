import pytest

from ddra.security.js_source import code_only, is_js, is_test_file


@pytest.mark.parametrize(
    "path",
    [
        "test/a.js",
        "tests/x/y.ts",
        "src/__tests__/a.tsx",
        "spec/a.mjs",
        "src/a.test.js",
        "lib/b.spec.cjs",
        "index.test.js",
    ],
)
def test_test_files_are_recognised(path: str) -> None:
    assert is_test_file(path)


@pytest.mark.parametrize("path", ["src/index.js", "lib/testing.js", "test/fixture.json", "contest/a.js", "README.md"])
def test_other_files_are_not_tests(path: str) -> None:
    assert not is_test_file(path)


def test_is_js_covers_all_suffixes() -> None:
    assert all(is_js(f"a{s}") for s in (".js", ".cjs", ".mjs", ".jsx", ".ts", ".tsx"))
    assert not is_js("a.json")


def test_comments_are_removed_and_strings_blanked() -> None:
    src = "a(); // it.skip(x)\n/* as any */ b('as any', \"x\", `t ${y}`)\n"
    out = code_only(src)
    assert "skip" not in out
    assert "any" not in out
    assert out.count("\n") == src.count("\n")
    assert "b('', \"\", `${y}`)" in out  # a template keeps its expressions as code


def test_escaped_quotes_and_unterminated_strings_stay_on_their_line() -> None:
    out = code_only("x = 'it\\'s';\ny = 'open\nexpect(z)")
    assert "expect(z)" in out


@pytest.mark.parametrize("terminator", ["\n", "\r", "\u2028", "\u2029"])
def test_every_js_line_terminator_ends_a_line_comment(terminator: str) -> None:
    assert code_only(f"a(); // note{terminator}return;") == f"a(); {terminator}return;"


@pytest.mark.parametrize("terminator", ["\n", "\r", "\u2028", "\u2029"])
def test_every_js_line_terminator_ends_an_unterminated_string(terminator: str) -> None:
    assert code_only(f"x = 'open{terminator}return;") == f"x = ''{terminator}return;"


def test_template_literals_still_span_lines() -> None:
    assert code_only("x = `a\u2028b\nc`; y();") == "x = ``\n; y();"
