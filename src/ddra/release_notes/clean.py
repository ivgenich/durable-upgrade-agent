"""Release-notes bytes to the text a model may read, plus a count per input class. Pure and deterministic.

Order: decode (huge, encodings, binary, lone surrogates; a refusal stops here), line ends, invisible characters,
HTML comments, links, role-like text, tags, encoded runs, long lines, total length. Invisible characters go early,
so a zero-width character cannot split a later pattern without leaving a visible `\\u200b` behind. Links go before
role-like text, so a removed label is never read as a link; role-like text goes before tags, so `<system>` and
`<|im_start|>` are named as what they are.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from ddra.release_notes import blobs, decode, invisible, lines, links, markup, roles

_STEPS: tuple[tuple[str, Callable[[str], tuple[str, int]]], ...] = (
    ("invisible_chars", invisible.escape),
    ("html_comments", markup.drop_comments),
    ("links", links.replace),
    ("role_like_text", roles.neutralize),
    ("html_tags", markup.escape_tags),
    ("encoded_text", blobs.remove),
    ("long_lines", lines.cut_lines),
    ("cut_total", lines.cut_total),
)


@dataclass(frozen=True)
class Cleaned:
    text: str | None  # None when refused
    refusal: str | None = None
    findings: dict[str, int] = field(default_factory=dict)  # input class -> how many were handled


def clean_text(text: str) -> Cleaned:
    found: dict[str, int] = {}
    text = invisible.normalize_newlines(text)
    for name, step in _STEPS:
        text, n = step(text)
        if n:
            found[name] = n
    return Cleaned(text, None, found)


def clean_bytes(raw: bytes) -> Cleaned:
    got = decode.from_bytes(raw)
    return clean_text(got.text) if got.text is not None else Cleaned(None, got.refusal)


def clean_api_text(text: str) -> Cleaned:
    got = decode.from_text(text)
    return clean_text(got.text) if got.text is not None else Cleaned(None, got.refusal)
