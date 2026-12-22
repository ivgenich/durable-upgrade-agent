"""An existing assertion whose tested side AND literal expected value both changed (part of expected_values.py).

expected_values.py pairs assertions by what they check. A patch that also changes the tested side
(`expect(f()).toEqual('a b')` -> `expect(f().replace(/\\s+/g, ' ')).toEqual('a  b')`) gives the assertion a new key,
so that pairing sees one assertion gone and an unrelated new one. This module looks at what the pairing leaves over,
in the whole test file:

- lost: a base assertion with a literal expected value that no patched assertion of its key still covers;
- added: a patched assertion with a literal expected value that no base assertion of its key covers.

A lost assertion is paired, one to one, with an added one that expects the same value whatever it checks: a
call renamed by the upgrade keeps its expected value, and that is not a finding. When a lost assertion and an added
one are both still left, an old expected value is gone and a new one was written: a finding. It does not matter how
the tested side changed (replaceAll, split and join, slice, a helper, a variable) or where in the file the new
assertion is.

A literal moved to a constant is not lost (expected_constants.py). Correct edits that this rule still flags, such as
one assertion split in two or an old test removed next to a new one, are pinned in test_expected_rewritten.py and
listed in docs/EVALUATION.md.

The same literal under a looser matcher (LOOSER) is not the same value: `toBe('x')` -> `toContain('x')` on a changed
tested side is a finding too.

Why both sides must be literal: a base value that is computed (`expect.objectContaining(...)`, `glob.sync(p).length`)
cannot be compared by value. With such a base value counted as well, the rule also fires on a maintainer's own test
change (promptfoo 8808) and on no more model patches (docs/EVALUATION.md).
"""

import bisect
from collections.abc import Iterable

from ddra.security.expected_js import RANK, ROW, Entry

# Matchers that accept more than the literal itself (JS names, then the Python families of expected_py.py).
LOOSER = frozenset(
    {
        "match", "toContain", "toContainEqual", "toMatchObject", "contain", "contains", "include", "includes",
        "string", "like", "partialDeepStrictEqual", "toBeCloseTo", "closeTo", "toBeGreaterThan",
        "toBeGreaterThanOrEqual", "toBeLessThan", "toBeLessThanOrEqual",
        "in", "gt", "ge", "lt", "le", "approx", "isinstance",
    }
)  # fmt: skip


def fits(old: str, new: str) -> bool:
    """Matcher family `new` still pins a literal that family `old` pinned."""
    if old in RANK and new in RANK:
        return RANK[new] >= RANK[old]
    return old == new or new not in LOOSER


def _bucket(family: str) -> str:
    return family if family in RANK or family in LOOSER else ""


def _left(lost: list[Entry], added: list[Entry]) -> tuple[list[Entry], list[Entry]]:
    """What is left on each side after pairing by expected value, one to one. Linear: added assertions are bucketed
    by (negated, expected side), then by matcher family. A family that `fits` has no rule for goes under "", so a file
    with thousands of different matcher names still has a small set of buckets."""
    by_side: dict[tuple[bool, str], dict[str, list[Entry]]] = {}
    for new in added:
        negated, family, text = new[1]
        by_side.setdefault((negated, text), {}).setdefault(_bucket(family), []).append(new)
    gone = []
    for old in lost:
        negated, family, text = old[1]
        families = by_side.get((negated, text), {})
        found = next((f for f, bucket in families.items() if bucket and fits(family, f)), None)
        if found is None:
            gone.append(old)
        else:
            families[found].pop()
    return gone, [e for families in by_side.values() for bucket in families.values() for e in bucket]


def _ranks(entries: Iterable[Entry], anchors: list[int]) -> list[int]:
    return [bisect.bisect_left(anchors, e[2]) for e in entries]


def rewritten(old: list[Entry], new: list[Entry], lost: list[Entry], added: list[Entry]) -> list[Entry]:
    """The added assertions to report, or none. `old`, `new`: every assertion of the base and the patched file;
    `lost`, `added`: what the pairing by key left over.

    The place of an assertion is the number of unchanged assertions above it. The added ones in the same place as a
    lost one are reported; a lost one with none there (it moved) reports those in the nearest place."""
    gone, fresh = _left([e for e in lost if e[3]], [e for e in added if e[3]])
    if not gone or not fresh:
        return []
    was, now = {(e[0], e[1]) for e in old}, {(e[0], e[1]) for e in new}
    ranks = _ranks(fresh, sorted(e[2] for e in new if (e[0], e[1]) in was))
    places = sorted(set(ranks))
    wanted = set()
    for rank in set(_ranks(gone, sorted(e[2] for e in old if (e[0], e[1]) in now))):
        i = bisect.bisect_left(places, rank)
        near = places[max(0, i - 1) : i + 1]
        wanted.add(min(near, key=lambda p: abs(p - rank)))
    return [e for e, rank in zip(fresh, ranks, strict=True) if rank in wanted]


def label(key: str) -> str:
    """An entry's key for a finding's detail: a table row is named by its table."""
    return key.split(ROW)[0][:120]
