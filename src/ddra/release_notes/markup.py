"""Markdown and HTML that hide text from a person but not from the model.

- HTML comments (`<!-- ... -->`, or one left open to the end) are removed, with a visible note: GitHub does not show
  them, so the model would read text the reviewer never saw.
- Every other tag-like `<` (followed by a letter, `/`, `!` or `?`) is written as `&lt;`, so `<script>`, `<details>`
  or `<img onerror=...>` reach the model as plain text and never as markup. `a < b` is left alone.
"""

import re

_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
_TAG_OPEN = re.compile(r"<(?=[A-Za-z/!?])")
COMMENT_NOTE = "[html comment removed]"


def drop_comments(text: str) -> tuple[str, int]:
    return _COMMENT.subn(COMMENT_NOTE, text)


def escape_tags(text: str) -> tuple[str, int]:
    return _TAG_OPEN.subn("&lt;", text)
