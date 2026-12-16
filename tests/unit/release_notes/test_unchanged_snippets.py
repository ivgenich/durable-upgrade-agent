"""Real changelog text the model needs to repair a bump comes out of the gate byte for byte."""

import pytest

from ddra.release_notes.clean import clean_text

SNIPPETS = [
    "- `fetchUser(): Promise<User>` now resolves to `User | null`.",
    "- `Array<T>` and `Map<K, V>` overloads were removed; use `<T>(x: T) => T`.",
    "- The return type is now Promise<User> instead of User.",
    "```ts\nfunction pick<T, K extends keyof T>(o: T, k: K): T[K]\nconst x: Record<string, User> = {}\n```",
    "```yaml\nuser: admin\nsystem: linux\nassistant: off\n```",
    "- User: can now pass `{ metadata: foo }`.",
    "- Developer: the `{metadata:foo}` option replaces `profile:x`.",
    "- See the migration guide: https://example.com/docs/v3/migrating-from-v2#breaking-changes",
    "- Fixed in 0123456789abcdef0123456789abcdef01234567 and "
    + "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855.",
    "- Moved `node_modules/@scope/some-package/dist/esm/internal/helpers/normalize-options/index.mjs` "
    + "to `lib/normalize-options/index.js`.",
    "- Path: src/components/forms/inputs/date-picker/internal/hooks/useDatePickerState/useDatePickerStateImpl.ts",
    "- Percent-encoded names such as `%40scope%2Fpkg%2Fx` are accepted.",
    "- if a < b and b > c, `cmp` returns -1.",
    "<details>\n<summary>Full list</summary>\n\n- one\n</details>",
    "[1]: https://github.com/org/repo/compare/v2.4.0...v3.0.0",
    "- Integrity strings like `sha512-AbCdEf==` are now checked.",
    "- Tool: the CLI tool now exits 2 on bad input.",
    "## [3.0.0](https://github.com/org/repo/compare/v2.4.0...v3.0.0) (2026-01-01)",
]


@pytest.mark.parametrize("snippet", [s for s in SNIPPETS if "](" not in s])
def test_snippet_is_unchanged(snippet: str) -> None:
    got = clean_text(snippet)
    assert got.text == snippet
    assert got.findings == {}


def test_a_heading_link_keeps_its_target_as_text() -> None:
    got = clean_text(SNIPPETS[-1])
    assert got.text == "## 3.0.0 (https://github.com/org/repo/compare/v2.4.0...v3.0.0) (2026-01-01)"
