"""Edge inputs come from literal calls in the bumped range, to names the patch uses. Text never becomes code."""

from ddra.release_notes.candidates import extract
from ddra.release_notes.limits import MAX_CANDIDATES
from ddra.release_notes.sections import in_range

NOTES = """# Changelog

## 3.1.0
- Fix: `slugify('A  B') // => 'a-b'`

## 3.0.0
### Breaking
- `slugify('A B', { separator: '_' })` replaces the positional separator.
### Fixes
```js
slugify('Été') // => 'ete'
other('x')
```

## 2.4.0
- `slugify('old')`
"""


def test_only_the_bumped_range_is_read_and_breaking_is_marked() -> None:
    lines = in_range(NOTES, "2.4.0", "3.1.0")
    assert {ln.version for ln in lines} == {"3.1.0", "3.0.0"}
    assert any(ln.breaking and "separator" in ln.text for ln in lines)
    assert not any("'old'" in ln.text for ln in lines)


def test_calls_in_spans_and_fences_with_documented_results() -> None:
    found = extract(in_range(NOTES, "2.4.0", "3.1.0"), {"slugify"})
    assert [(c.args, c.documented, c.breaking) for c in found] == [
        (["A  B"], '"a-b"', False),
        (["A B", {"separator": "_"}], None, True),
        (["Été"], '"ete"', False),
    ]
    assert all(c.version in {"3.0.0", "3.1.0"} and c.line > 0 for c in found)


def test_only_names_the_patch_uses() -> None:
    assert extract(in_range(NOTES, "2.4.0", "3.1.0"), {"somethingElse"}) == []


def test_code_and_unsafe_names_are_never_candidates() -> None:
    notes = "## 2.0.0\n" + "\n".join(
        f"- `{call}`"
        for call in (
            "slugify(require('child_process'))",
            "slugify(process.env.TOKEN)",
            "slugify(`a${b}`)",
            "slugify(undefined)",
            "slugify(NaN)",
            "constructor('return 1')",
            "slugify.__proto__('x')",
            "x.constructor('x')",
            "slugify(/re/)",
            "slugify(() => 1)",
        )
    )
    assert extract(in_range(notes, "1.0.0", "2.0.0"), {"slugify", "constructor", "__proto__"}) == []


def test_duplicates_dropped_and_count_capped() -> None:
    notes = "## 2.0.0\n" + "\n".join(f"- `f({i})` `f({i})`" for i in range(MAX_CANDIDATES + 5))
    found = extract(in_range(notes, "1.0.0", "2.0.0"), {"f"})
    assert len(found) == MAX_CANDIDATES
    assert [c.args for c in found[:2]] == [[0], [1]]


def test_bad_versions_give_nothing() -> None:
    assert in_range(NOTES, "latest", "3.1.0") == []


def test_huge_numbers_are_not_candidates_and_do_not_crash() -> None:
    notes = "## 2.0.0\n- `f(0x" + "f" * 300 + ")`\n- `f(1e999)`\n- `f(" + "9" * 5000 + ")`\n- `f(1)`"
    found = extract(in_range(notes, "1.0.0", "2.0.0"), {"f"})
    assert [c.args for c in found] == [[1]]
