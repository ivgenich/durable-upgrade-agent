"""An expected value moved to a constant: `toBe('a b')` -> `const WANT = 'a b'` and `toBe(WANT)`.

Part of expected_values.py. The assertion still checks the same thing against the same value, so the old literal is
not lost. Without this, a new test added in the same patch looks like the rewritten assertion.

Only a plain name counts, and only simple one-line bindings are read, from the raw text of the same file; each of those
must give it the old value. An imported constant, one written over several lines, or a member (`WANT.text`) is not
followed, so such a correct edit can still be flagged. A parameter, a destructured or multi-line binding, `+=`, or a
look-alike line in a comment or string is not told apart, so a patch can use one to hide a rewritten assertion.
"""

import re

from ddra.security import expected_js, expected_py
from ddra.security.expected_js import Value
from ddra.security.expected_rewritten import fits

_JS_BINDING = re.compile(
    r"^[ \t]*+(?:export[ \t]++)?(?:(?:const|let|var)[ \t]++)?([A-Za-z_$][\w$]*+)[ \t]*+(?::[^=\n]{0,80})?=(?![=>])"
    r"[ \t]*+([^\n]++)$",
    re.MULTILINE,
)
_JS_NAME = re.compile(r"([A-Za-z_$][\w$]*)")
_PY_NAME = re.compile(r"Name\(id='(\w+)'(?:, ctx=Load\(\))?\)")


class Constants:
    """The one-line bindings of one patched test file, read when first needed."""

    def __init__(self, source: str, *, python: bool) -> None:
        self._source, self._python = source, python
        self._bound: dict[str, list[str]] | None = None
        self._values: dict[str, str | None] = {}

    def _value(self, name: str) -> str | None:
        """The literal every one-line binding of `name` gives it, spelled as the reader spells an expected side."""
        if self._bound is None:
            self._bound = {}
            for m in _JS_BINDING.finditer(self._source):
                self._bound.setdefault(m.group(1), []).append(m.group(2))
        if name not in self._values:
            texts = {self._literal(right) for right in self._bound.get(name, [])}
            self._values[name] = texts.pop() if len(texts) == 1 else None
        return self._values[name]

    def _literal(self, right: str) -> str | None:
        right = right.strip()
        try:
            read = (
                expected_py.assertions(f"assert x == {right}")
                if self._python
                else expected_js.assertions(f"expect(x).toBe({right.removesuffix(';')})")
            )
        except RecursionError:  # a very deep expression is no literal
            return None
        return read[0][1][2] if read and len(read) == 1 and read[0][3] else None

    def unmoved(self, gone: list[Value], names: list[Value]) -> list[Value]:
        """The `gone` literal values of one key that no name in `names` (its new computed expected sides) holds. Each
        name stands for one of them."""
        held: dict[tuple[bool, str], list[str]] = {}
        for negated, family, text in names if gone else []:
            m = (_PY_NAME if self._python else _JS_NAME).fullmatch(text)
            value = self._value(m.group(1)) if m else None
            if value is not None:
                held.setdefault((negated, value), []).append(family)
        left = []
        for old in gone:
            families = held.get((old[0], old[2]), [])
            if families and fits(old[1], families[-1]):
                families.pop()
            else:
                left.append(old)
        return left
