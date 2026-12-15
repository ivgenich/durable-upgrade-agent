"""Just enough of npm's semver ranges to say whether a workspace package's own version satisfies a range.

Used for one question only (would yarn link the workspace package, or fetch the range from the registry?), so it
answers None for anything it does not fully understand, and the caller treats None as "not satisfied".
Supports: `*`, ``, `x` ranges (`1.x`, `1`), exact (`=`), `^`, `~`, `>=`, `>`, `<=`, `<`, space-joined comparators,
`a - b` hyphen ranges and `||`. Prerelease versions satisfy only an exact match.
"""

import re

_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?")
_PARTIAL = re.compile(r"v?(\d+|[xX*])(?:\.(\d+|[xX*]))?(?:\.(\d+|[xX*]))?")
_OP = re.compile(r"(\^|~|>=|<=|>|<|=)?\s*(.+)")

type Triple = tuple[int, int, int]


def _version(text: str) -> tuple[Triple, bool] | None:
    m = _VERSION.fullmatch(text.strip())
    if m is None:
        return None
    return (int(m[1]), int(m[2]), int(m[3])), "-" in text.split("+", 1)[0]


def _partial(text: str) -> list[int | None] | None:
    m = _PARTIAL.fullmatch(text.strip())
    if m is None:
        return None
    parts: list[int | None] = []
    for g in m.groups():
        parts.append(None if g is None or g in "xX*" else int(g))
    for i, p in enumerate(parts):  # 1.x.3 is not a range
        if p is None and any(q is not None for q in parts[i + 1 :]):
            return None
    return parts


def _bounds(op: str, parts: list[int | None]) -> tuple[Triple | None, bool, Triple | None, bool] | None:
    """(low, low inclusive, high, high inclusive) for one comparator; None bound = open."""
    major, minor, patch = parts
    known = [p for p in parts if p is not None]
    floor: Triple = (major or 0, minor or 0, patch or 0)
    if not known:
        return (None, True, None, True) if op in ("", "=", ">=", "<=", "^", "~") else None
    if op in ("", "="):
        if len(known) == 3:
            return floor, True, floor, True
        return floor, True, _next(known), False
    if op == ">=":
        return floor, True, None, True
    if op == ">":
        return (floor, False, None, True) if len(known) == 3 else (_next(known), True, None, True)
    if op == "<":
        return None, True, floor, False
    if op == "<=":
        return (None, True, floor, True) if len(known) == 3 else (None, True, _next(known), False)
    if op == "~":
        return floor, True, _next(known[:2] if len(known) >= 2 else known), False
    if op == "^":
        assert major is not None
        if major > 0 or len(known) == 1:
            return floor, True, (major + 1, 0, 0), False
        if (minor or 0) > 0 or len(known) == 2:
            return floor, True, (0, (minor or 0) + 1, 0), False
        return floor, True, (0, 0, (patch or 0) + 1), False
    return None


def _next(known: list[int]) -> Triple:
    if len(known) == 1:
        return (known[0] + 1, 0, 0)
    if len(known) == 2:
        return (known[0], known[1] + 1, 0)
    return (known[0], known[1], known[2] + 1)


def _in(v: Triple, b: tuple[Triple | None, bool, Triple | None, bool]) -> bool:
    low, low_inc, high, high_inc = b
    if low is not None and (v < low or (v == low and not low_inc)):
        return False
    return not (high is not None and (v > high or (v == high and not high_inc)))


def satisfies(version: str, spec: str) -> bool | None:
    """True or False when both are understood; None otherwise."""
    parsed = _version(version)
    if parsed is None:
        return None
    v, pre = parsed
    answers: list[bool] = []
    for alternative in spec.split("||"):
        alt = alternative.strip()
        if " - " in alt:
            lo, _, hi = alt.partition(" - ")
            alt = f">={lo.strip()} <={hi.strip()}"
        ok = True
        for comp in alt.split() or [""]:
            m = _OP.fullmatch(comp) if comp else None
            op, rest = (m[1] or "", m[2]) if m else ("", "*")
            if pre:  # a prerelease satisfies only its own exact version
                return spec.strip().lstrip("=v") == version.strip().lstrip("v")
            parts = _partial(rest)
            bounds = _bounds(op, parts) if parts is not None else None
            if bounds is None:
                return None
            ok = ok and _in(v, bounds)
        answers.append(ok)
    return any(answers)
