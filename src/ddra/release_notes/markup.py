"""Markdown and HTML that hide text from a person reading the rendered notes, but not from the model.

- HTML comments (`<!-- ... -->`, or one left open to the end, which also hides the rest on GitHub) are removed,
  with a visible note. Their line breaks are kept, so line numbers do not move.
- Markdown comments, a link reference definition whose target is `#` or `<>` (`[//]: # (...)`,
  `[comment]: <> (...)`), are removed the same way.
- An HTML tag that hides its content (`hidden`, or a style with `display:none`, `visibility:hidden` or
  `font-size:0`) gets a visible note in front of it; its content stays, so the model sees what was hidden and that
  it was hidden.
Other tags stay as written: the model reads the raw text, so they hide nothing from it.
"""

from ddra.release_notes import rx

_COMMENT = rx.compile(r"(?s)<!--.*?(?:-->|\z)")
_MD_COMMENT = rx.compile(r"(?m)^[ ]{0,3}\[[^\]\n]{1,300}\]:[ \t]*(?:#|<>)(?:[ \t][^\n]*)?$")
_HIDING_TAG = rx.compile(
    r"(?i)<[a-z][a-z0-9-]{0,20}[^<>\n]{0,300}?(?:\shidden(?:[\s=/>])|"
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?:[^.0-9]|$))"
)
COMMENT_NOTE = "[html comment removed]"
MD_COMMENT_NOTE = "[markdown comment removed]"
HIDDEN_NOTE = "[html hidden from readers:]"


def _keep_lines(note: str, removed: str) -> str:
    return note + "\n" * removed.count("\n")


def drop_comments(text: str) -> tuple[str, int]:
    return rx.subn(_COMMENT, lambda m: _keep_lines(COMMENT_NOTE, m.group()), text)


def drop_markdown_comments(text: str) -> tuple[str, int]:
    return rx.subn(_MD_COMMENT, MD_COMMENT_NOTE, text)


def mark_hiding_tags(text: str) -> tuple[str, int]:
    return rx.subn(_HIDING_TAG, lambda m: f"{HIDDEN_NOTE} {m.group()}", text)
