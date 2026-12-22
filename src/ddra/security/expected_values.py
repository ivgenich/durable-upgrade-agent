"""Changed expected values: a test-file edit that keeps what an assertion checks and changes what it expects.

Counting assertions (patch_integrity, py_integrity) misses the simplest way to make a failing test pass: change the
expected value to whatever the broken code now returns. Here each assertion in a test file becomes a key (what it
checks: the actual side, trivial wrappers taken off) and a value (negated or not, the matcher family, the expected
side), read by expected_js.py and expected_py.py. A key that is in the base and in the patched file, where the
patched file has a value no base value covers and the base has a value the patched file dropped, is a changed
expected value, when the new expected side is a literal (a string, number, constant, regex, or an array or object of
them: the value a model would copy from a failing run).

So these are caught: a changed literal; the same literal under a matcher of another family (`toBe('x')` ->
`toMatch(/x/)`) or a looser one (`assert.strictEqual` -> `assert.equal`); an added `.not`; a wrapped actual side
(`expect(String(f()))`); chai's `expect().to.equal` and `should`; Python's reversed `assert 'y' == f()` and
`pytest.approx`; a changed expected cell in an `it.each` or `pytest.mark.parametrize` row, and a row deleted from such
a table or replaced by another. Assertions pair one to one per key, so an old value still asserted at another site
(another test, a duplicate) does not hide a change at this one. A base value is covered by
the same literal in the same family, or a stricter one, so `toBe('x')` -> `toEqual('x')` is not a change; literals
compare by value, not spelling (js_literals.py).

A changed actual side with a changed literal expected value is caught too, wherever in the file the new assertion is
(expected_rewritten.py). An old literal moved to a constant of the file is not a change (expected_constants.py).

Not caught: an old assertion kept in code that never runs (an unused function) next to the changed one, a new
assertion, a new test, a renamed call that keeps its expected value, a changed actual side that keeps its expected
value (`f()` -> `f().replace('b', 'a')`), a computed expected side (`glob.sync(p).length` -> `globSync(p).length`),
an expected value in a variable (`const want = ...`) or in another form that is not a plain literal (`String('x')`,
`'x' as any`), a form the readers do not know (`toBeTruthy()`, `assert(a === b)`, `?.toBe`, `['toBe']`, an alias of
`expect`), an assertion inside a helper, a table in a variable or a
template-literal table, and snapshot files. An agent cannot write
snapshot files at all (core/path_policy.py allows JS/TS and Python source only). A file that does not lex or
parse gives no finding here (the other gates still run).
"""

from collections import Counter
from dataclasses import dataclass

from ddra.security import expected_js, expected_py
from ddra.security.expected_constants import Constants
from ddra.security.expected_js import RANK, ROW, Entry, Value
from ddra.security.expected_rewritten import label, rewritten
from ddra.security.reasons import Finding, Reason

MAX_BYTES = 2_000_000  # a larger file gives no finding here (patch_integrity and diff_limits still apply)


@dataclass(frozen=True)
class Changed:
    line: int  # 1-based line of the changed assertion in the patched file
    key: str  # what the assertion checks, for the finding's detail
    same_check: bool = True  # False: what it checks changed too (expected_rewritten.py)


def _covers(old: Value, new: Value) -> bool:
    """The old check still holds under the new one: same negation and expected side, and the same family or a
    stricter one (strict > eq > loose)."""
    if old[0] != new[0] or old[2] != new[2]:
        return False
    return old[1] == new[1] or (old[1] in RANK and new[1] in RANK and RANK[new[1]] >= RANK[old[1]])


def _unmatched(
    old: list[Value], new: list[tuple[Value, int, bool]]
) -> tuple[list[Value], list[tuple[Value, int, bool]]]:
    """Pair each base assertion of one key with one patched assertion that covers it (the same value first, then a
    stricter form), one to one: what is left on each side has no partner. An old value still asserted elsewhere
    under the same key pairs with that one assertion only, so a second site that changed is still left over.
    Linear: assertions are bucketed by value; a stricter partner is looked up per stricter family."""
    by_value: dict[Value, list[tuple[Value, int, bool]]] = {}
    for item in new:
        by_value.setdefault(item[0], []).append(item)
    rest_old = []
    for o in old:
        bucket = by_value.get(o)
        if bucket:
            bucket.pop()
        else:
            rest_old.append(o)
    by_side: dict[Value, list[tuple[Value, int, bool]]] = {}
    for bucket in by_value.values():
        for item in bucket:
            by_side.setdefault(item[0], []).append(item)
    gone = []
    for o in rest_old:
        stricter = [f for f in RANK if o[1] in RANK and RANK[f] > RANK[o[1]]]
        bucket = next((b for f in stricter if (b := by_side.get((o[0], f, o[2])))), None)
        if bucket:
            bucket.pop()
        else:
            gone.append(o)
    return gone, [item for bucket in by_side.values() for item in bucket]


def _changed(old: list[Entry], new: list[Entry], constants: Constants) -> list[Changed]:
    before: dict[str, list[Value]] = {}
    for key, value, _, _ in old:
        before.setdefault(key, []).append(value)
    after: dict[str, list[tuple[Value, int, bool]]] = {}
    for key, value, line, literal in new:
        after.setdefault(key, []).append((value, line, literal))
    at = {(key, value): (line, literal) for key, value, line, literal in reversed(old)}  # the topmost site
    out: list[Changed] = []
    lost: list[Entry] = []
    extra: list[Entry] = []
    for key, was in before.items():
        gone, added = _unmatched(was, after.pop(key, []))
        literals = [line for _, line, literal in added if literal]
        if gone:  # the base expected something here that no patched assertion of this key still expects
            out += [Changed(line, key[:120]) for line in literals]
            names = [value for value, _, literal in added if not literal]
            lost += [(key, value, *at[(key, value)]) for value in constants.unmoved(gone[len(literals) :], names)]
        else:
            extra += [(key, *item) for item in added]
    extra += [(key, *item) for key, items in after.items() for item in items]
    out += [Changed(e[2], label(e[0]), same_check=False) for e in rewritten(old, new, lost, extra)]
    out += _rows_dropped(old, new)
    return sorted(set(out), key=lambda c: c.line)


def _rows_dropped(old: list[Entry], new: list[Entry]) -> list[Changed]:
    """A table row of the base (input cells and expected value) that is gone from a table still in the patched file:
    deleted, or replaced by another row. Rows whose expected cell changed are caught above; this adds the rest."""
    tables: dict[str, list[tuple[str, Value, int]]] = {}
    for key, value, line, _ in new:
        if ROW in key:
            tables.setdefault(key.split(ROW)[0], []).append((key, value, line))
    kept = Counter((key, value) for key, value, _, _ in new if ROW in key)
    old_rows = Counter((k, v) for k, v, _, _ in old if ROW in k)
    still = {k for k, _, _, _ in new if ROW in k}
    at: dict[str, int] = {}
    out: list[Changed] = []
    for key, value, _, _ in old:
        table = key.split(ROW)[0] if ROW in key else None
        if table is None or table not in tables:
            continue  # not a row, or the whole table went away (the integrity gates count removed tests)
        if kept[(key, value)]:
            kept[(key, value)] -= 1
            continue
        if key in still:
            continue  # the same input is still there with another expected value: reported above
        if table not in at:
            fresh = [line for k, v, line in tables[table] if not old_rows[(k, v)]]
            at[table] = fresh[0] if fresh else tables[table][0][2]
        out.append(Changed(at[table], table[:120]))
    return out


def changed_expected(path: str, old: bytes, new: bytes) -> list[Changed]:
    """Assertions in a test file whose expected side changed, on the same tested side or on a changed one."""
    if not old or len(old) > MAX_BYTES or len(new) > MAX_BYTES:
        return []
    reader = expected_py.assertions if path.endswith(".py") else expected_js.assertions
    before = reader(old.decode("utf-8", errors="replace"))
    source = new.decode("utf-8", errors="replace")
    after = reader(source)
    if before is None or after is None:
        return []
    return _changed(before, after, Constants(source, python=path.endswith(".py")))


def findings(path: str, old_bytes: bytes, new_bytes: bytes) -> list[Finding]:
    """One finding per test file whose existing assertions now expect other values (security.expected_values)."""
    changed = changed_expected(path, old_bytes, new_bytes)
    if not changed:
        return []
    lines = ", ".join(str(c.line) for c in changed[:10])
    what = (
        "an existing assertion keeps what it checks and now expects a different value"
        if changed[0].same_check
        else "an assertion's literal expected value is gone and a new or rewritten assertion expects a different one"
    )
    detail = f"line {lines}: {what} ({changed[0].key}); a fix changes the code, not the expected result"
    return [Finding(Reason.EXPECTED_VALUE_CHANGED, path, detail, tuple(sorted({c.line for c in changed})))]
