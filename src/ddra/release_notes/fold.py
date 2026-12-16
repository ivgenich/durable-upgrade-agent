"""A matching copy of text: NFKC per character, Cyrillic and Greek look-alike letters folded to Latin, invisible
characters dropped. Rules match on the copy and replace the same span of the original, so `<system>` written with
fullwidth brackets, `System:` with a Cyrillic S, and `Sys<U+200B>tem:` are found the way `<system>` and `System:`
are. Only Cyrillic and Greek are folded (the same scripts the patch's look-alike gate checks); look-alikes from
other scripts are not."""

import unicodedata
from collections.abc import Callable

from ddra.core import hidden_chars
from ddra.release_notes import rx

_LOOKALIKE = dict(
    zip(
        "АВЕЅІЈКМНОРСТХУаеорсхуѕіјһԁΑΒΕΖΗΙΚΜΝΟΡΤΥΧαικνορτυ",
        "ABESIJKMHOPCTXYaeopcxysijhdABEZHIKMNOPTYXaikvoptu",
        strict=True,
    )
)


_FOLDED: dict[str, str] = {}


def _fold_char(ch: str) -> str:
    got = _FOLDED.get(ch)
    if got is None:
        got = (
            ""
            if hidden_chars.is_hidden(ch)
            else "".join(_LOOKALIKE.get(c, c) for c in unicodedata.normalize("NFKC", ch))
        )
        if len(_FOLDED) < 65_536:
            _FOLDED[ch] = got
    return got


def folded(text: str) -> tuple[str, list[int]]:
    """The copy, and for each of its characters the index of the original character it came from."""
    out: list[str] = []
    origin: list[int] = []
    for i, ch in enumerate(text):
        f = ch if ch.isascii() else _fold_char(ch)
        if len(f) == 1:
            out.append(f)
            origin.append(i)
        elif f:
            out.append(f)
            origin.extend([i] * len(f))
    return "".join(out), origin


def sub(pattern: rx.Pattern, text: str, repl: Callable[[str], str], group: int = 0) -> tuple[str, int]:
    """Replace, in `text`, the original span of each match of `pattern` (its `group`) on the folded copy.
    ASCII text is its own folded copy."""
    copy, origin = (text, None) if text.isascii() else folded(text)
    spans: list[tuple[int, int]] = []
    for m in pattern.finditer(copy):
        a, b = m.start(group), m.end(group)
        if b > a:
            spans.append((a, b) if origin is None else (origin[a], origin[b - 1] + 1))
    out: list[str] = []
    at = 0
    for a, b in spans:
        out += [text[at:a], repl(text[a:b])]
        at = b
    out.append(text[at:])
    return "".join(out), len(spans)
