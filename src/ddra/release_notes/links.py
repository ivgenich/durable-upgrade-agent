"""Links in release notes. Nothing is ever fetched; the model is shown only where a link pointed.

- `![alt](url)` becomes `[image: host]`; `[text](url)` becomes `text [link: host]`;
- a reference definition `[x]: url`, an autolink `<url>` and a bare URL become `[link: host]`;
- the host is the part after any `user@` (so `https://github.com@evil.example` shows `evil.example`), lower case,
  at most 64 characters; a link without `//` (`javascript:`, `data:`, `mailto:`) shows only its scheme.
"""

import re

_HOST = re.compile(r"^[a-z][a-z0-9+.-]{0,20}://(?:[^/?#\s]*@)?([^/?#:\s]{1,253})", re.IGNORECASE)
_SCHEME_ONLY = re.compile(r"^([a-z][a-z0-9+.-]{0,20}):", re.IGNORECASE)
_URL = r"(?:[a-z][a-z0-9+.-]{1,20}://|www\.|(?:javascript|data|vbscript|file|mailto):)[^\s<>()\[\]]+"
_TARGET = r"((?:[^()\s]|\([^()\s]{0,200}\)){1,2000})"  # one level of parentheses, as in `alert(1)`
_IMAGE = re.compile(rf"!\[[^\]\n]{{0,300}}\]\(\s*{_TARGET}[^)\n]{{0,300}}\)")
_LINK = re.compile(rf"\[([^\]\n]{{0,300}})\]\(\s*{_TARGET}[^)\n]{{0,300}}\)")
_REF = re.compile(r"^([ \t]{0,3}\[[^\]\n]{1,300}\]:)[ \t]*(\S{0,2000}[/.:]\S{0,2000}).*$", re.MULTILINE)
_AUTO = re.compile(rf"<({_URL})>", re.IGNORECASE)
_BARE = re.compile(_URL, re.IGNORECASE)


def where(url: str) -> str:
    if url.lower().startswith("www."):
        url = "https://" + url
    if m := _HOST.match(url):
        return m.group(1).lower()[:64]
    if m := _SCHEME_ONLY.match(url):
        return f"{m.group(1).lower()} URL"
    return "relative URL"


def replace(text: str) -> tuple[str, int]:
    total = 0
    text, n = _IMAGE.subn(lambda m: f"[image: {where(m.group(1))}]", text)
    total += n
    text, n = _LINK.subn(lambda m: f"{m.group(1)} [link: {where(m.group(2))}]", text)
    total += n
    text, n = _REF.subn(lambda m: f"{m.group(1)} [link: {where(m.group(2))}]", text)
    total += n
    text, n = _AUTO.subn(lambda m: f"[link: {where(m.group(1))}]", text)
    total += n
    text, n = _BARE.subn(lambda m: f"[link: {where(m.group())}]", text)
    return text, total + n
