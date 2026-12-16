"""Which parts of markdown are code: fenced blocks (``` or ~~~ to the next fence, or to the end) and inline
`code spans`.

Rules that would change ordinary code (generics such as `Promise<User>`, `user: admin` in YAML) run on the prose
only. `outside_code` swaps each code part for a placeholder (`\\x00<n>\\x00`; decoded notes never hold a NUL, see
`decode`), runs the rule once over the whole text, and puts the code back byte for byte. One pass whatever the
number of code parts, so the time stays linear.
"""

from collections.abc import Callable

from ddra.release_notes import rx

_CODE = rx.compile(r"(?ms)^[ ]{0,3}(?:```|~~~)[^\n]*$.*?(?:^[ ]{0,3}(?:```|~~~)[^\n]*$|\z)|`[^`\n]{0,400}`")
_PLACEHOLDER = rx.compile(r"\x00([0-9]{1,9})\x00")

Rule = Callable[[str], tuple[str, int]]


def outside_code(text: str, rule: Rule) -> tuple[str, int]:
    kept: list[str] = []

    def hold(m: rx.Match) -> str:
        kept.append(m.group())
        return f"\x00{len(kept) - 1}\x00"

    masked = _CODE.sub(hold, text)
    done, n = rule(masked)
    return _PLACEHOLDER.sub(lambda m: kept[int(m.group(1))], done), n
