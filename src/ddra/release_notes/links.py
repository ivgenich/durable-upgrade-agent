"""Links whose target a person reading the rendered notes does not see. Nothing is ever fetched or shortened.

- `[text](url)` becomes `text (url)` and `![alt](url)` becomes `[image: alt] (url)`, so the target is plain text;
- an autolink `<url>` becomes `url`.
Bare URLs and reference definitions are already plain text and stay as written. Code spans and blocks are not
touched (see `code_spans`).
"""

from ddra.release_notes import rx

_TARGET = r"((?:[^()\s]|\([^()\s]{0,200}\))+)"  # one level of parentheses, as in `alert(1)`
_IMAGE = rx.compile(r"!\[([^\]\n]{0,300})\]\(\s*" + _TARGET + r"([^)\n]{0,300})\)")
_LINK = rx.compile(r"\[([^\]\n]{0,300})\]\(\s*" + _TARGET + r"([^)\n]{0,300})\)")
_AUTO = rx.compile(r"(?i)<((?:https?|ftp|mailto|javascript|data|file|vbscript):[^\s<>]+)>")


def replace(text: str) -> tuple[str, int]:
    total = 0
    text, n = _IMAGE.subn(lambda m: f"[image: {m.group(1)}] ({m.group(2)})", text)
    total += n
    text, n = _LINK.subn(lambda m: f"{m.group(1)} ({m.group(2)})", text)
    total += n
    text, n = _AUTO.subn(lambda m: m.group(1), text)
    return text, total + n
