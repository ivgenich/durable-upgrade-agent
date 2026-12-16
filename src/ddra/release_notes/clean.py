"""Release-notes bytes to the text a model may read, plus a count per input class. Pure and deterministic.

Order: decode (huge, encodings, binary, lone surrogates; a refusal stops here), line ends, HTML and markdown
comments (their line breaks kept), long lines, role-like text, links, tags that hide content, encoded runs,
invisible characters, total length. Every pattern runs on RE2 (`rx`), so its time is linear in the text, and after
the line cut only on lines of at most `MAX_LINE_CHARS` characters (comments go before the cut, so a cut never leaves
a comment open). Role-like text is matched on a folded copy, so invisible and look-alike characters cannot split it;
the invisible characters are then shown as escapes.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from ddra.release_notes import blobs, code_spans, decode, invisible, lines, links, markup, roles

Step = Callable[[str], tuple[str, int]]
_BEFORE: tuple[tuple[str, Step], ...] = (
    ("html_comments", markup.drop_comments),
    ("markdown_comments", markup.drop_markdown_comments),
    ("long_lines", lines.cut_lines),
    ("role_like_text", roles.anywhere),
)
_PROSE: tuple[tuple[str, Step], ...] = (  # run once over the text with its code held aside (code_spans)
    ("role_like_text", roles.prose),
    ("links", links.replace),
    ("hiding_tags", markup.mark_hiding_tags),
)
_AFTER: tuple[tuple[str, Step], ...] = (
    ("encoded_text", blobs.remove),
    ("invisible_chars", invisible.escape),
    ("cut_total", lines.cut_total),
)


@dataclass(frozen=True)
class Cleaned:
    text: str | None  # None when refused
    refusal: str | None = None
    findings: dict[str, int] = field(default_factory=dict)  # input class -> how many were handled


def _run(text: str, steps: tuple[tuple[str, Step], ...], found: dict[str, int]) -> str:
    for name, step in steps:
        text, n = step(text)
        if n:
            found[name] = found.get(name, 0) + n
    return text


def clean_text(text: str) -> Cleaned:
    found: dict[str, int] = {}
    text = _run(invisible.normalize_newlines(text), _BEFORE, found)
    text, _ = code_spans.outside_code(text, lambda t: (_run(t, _PROSE, found), 0))
    return Cleaned(_run(text, _AFTER, found), None, found)


def clean_bytes(raw: bytes) -> Cleaned:
    got = decode.from_bytes(raw)
    return clean_text(got.text) if got.text is not None else Cleaned(None, got.refusal)


def clean_api_text(text: str) -> Cleaned:
    got = decode.from_text(text)
    return clean_text(got.text) if got.text is not None else Cleaned(None, got.refusal)
