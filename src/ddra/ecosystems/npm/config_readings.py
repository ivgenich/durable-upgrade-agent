"""More readings of the paths in a runner config or a file it loads, next to config_strings.strings().

strings() pairs quotes from left to right, so one odd quote (an apostrophe in a comment, a template with `${...}`)
shifts the pairs after it and hides a real path. These readings do not depend on what came before:

    segments()  the text between any two neighbouring quotes of one kind, and the tail after a template's `${...}`
    joined()    the literal arguments of a call, joined: path.join(__dirname, 'test', 'env.js'), and the literal
                after `__dirname +` or in `${__dirname}/...`
    words()     every plain word of a YAML file, for `require: test/hooks.js`

option_values() cuts out the value of an option (`root: path.join(__dirname, 'app')`), and nothing after it.

A piece that is no path names no file and costs nothing. Every reading is linear in the text.
"""

import re
from collections.abc import Iterator

MAX_PATH = 300  # a longer piece is no path (config_refs skips it too)
_HERE = r"(?:__dirname|import\.meta\.dirname|process\.cwd\(\))"
_TEXT = r""""([^"\n]{0,300})"|'([^'\n]{0,300})'|`([^`$\n]{0,300})`"""
_ARGUMENT = re.compile(rf"[(,]\s*(?:{_TEXT})(?=\s*(,?))")
_PATH_CALL = re.compile(r"""\b(?:join|resolve)\s*\([^'"`]*$""")
_AFTER_HERE = re.compile(rf"""\b{_HERE}\s*\+\s*(?:{_TEXT})|\$\{{\s*{_HERE}\s*\}}([^`$\n]{{1,300}})""")
_WORD = re.compile(r"""[^\s,\[\]{}'"#]+""")
_ALIAS = re.compile(r"""\b(?:alias|moduleNameMapper)\b["']?\s*:\s*([{\[])""")

_VALUE_CHARS = 300  # a longer value of one option is cut here


def _value_pattern() -> re.Pattern[str]:
    """One JS value up to the `,`, `;`, bracket or line end after it: literals, names, operators and calls. Every
    repeat is possessive, so a match never goes back over the text."""
    literal = r""""[^"\n]*+"|'[^'\n]*+'|`[^`]*+`"""
    call = r"\((?:[^()\"'`]|" + literal + r")*+\)"
    for _ in range(5):  # path.resolve(path.dirname(fileURLToPath(new URL('.', import.meta.url))), 'app')
        call = r"\((?:[^()\"'`]|" + literal + "|" + call + r")*+\)"
    return re.compile(r"(?:[^\"'`(){}\[\],;\n]|" + literal + "|" + call + ")*+")


_VALUE = _value_pattern()


def option_values(text: str, option: re.Pattern[str]) -> Iterator[str]:
    """The text of each value of `option` (a pattern that ends where the value starts). A value that is not closed in
    _VALUE_CHARS characters, or that starts with an odd quote, is the rest of the line."""
    for match in option.finditer(text):
        start, end = match.end(), match.end() + _VALUE_CHARS
        value = _VALUE.match(text, start, end)
        stop = value.end() if value is not None else start
        yield text[start:end].split("\n", 1)[0] if text[stop : stop + 1] in ("(", '"', "'", "`") else text[start:stop]


def segments(text: str) -> list[str]:
    """What stands between two neighbouring quotes of one kind: on one line, or over lines for a template. A string
    with no quote of its own kind inside is always one of these, whatever stands before it."""
    out: list[str] = []
    for quote in "\"'":
        if quote in text:
            for line in text.split("\n"):
                out += [piece for piece in line.split(quote)[1:-1] if 0 < len(piece) <= MAX_PATH]
    for piece in text.split("`")[1:-1]:
        if "${" in piece:
            out += [tail for part in piece.split("}")[1:] if 0 < len(tail := part.split("${")[0]) <= MAX_PATH]
        elif 0 < len(piece) <= MAX_PATH:
            out.append(piece)
    return out


def _text(match: re.Match[str], groups: int) -> str:
    return next((g for g in match.groups()[:groups] if g is not None), "")


def joined(text: str) -> list[str]:
    """Paths put together from literal parts: two or more literal arguments in a row of any call, one of
    path.join or path.resolve, and what follows `__dirname`."""
    out = [_text(m, 4).lstrip("/") for m in _AFTER_HERE.finditer(text)]
    run: list[str] = []
    start = following = -1
    for match in _ARGUMENT.finditer(text):
        if match.start() != following:
            out += _close(text, start, run)
            run, start = [], match.start()
        run.append(_text(match, 3))
        following = match.start(4) if match.group(4) else -1
    return [*out, *_close(text, start, run)]


def _close(text: str, start: int, run: list[str]) -> list[str]:
    if not run or (len(run) == 1 and not _PATH_CALL.search(text[max(0, start - 100) : start + 1])):
        return []
    path = "/".join(part.strip("/") for part in run[:20])
    return [path] if len(path) <= MAX_PATH else []


def words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text) if len(w) <= MAX_PATH]


def without_aliases(text: str) -> str:
    """The text with the values of `alias` and `moduleNameMapper` left out: they name folders to search."""
    out: list[str] = []
    pos = 0
    while (found := _ALIAS.search(text, pos)) is not None:
        end = text.find("}" if found.group(1) == "{" else "]", found.end())
        if end < 0:
            break
        out.append(text[pos : found.end()])
        pos = end
    return "".join((*out, text[pos:]))
