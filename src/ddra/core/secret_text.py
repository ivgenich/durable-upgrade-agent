"""Mask secrets in text before it goes to the model or into a recorded step.

Only forms that are secrets by their shape: private key blocks, tokens with a known prefix, JSON web tokens, npm
registry credentials, and a long random-looking password inside a URL. A plain `password = "..."` in a source file is
not masked: tests are full of such lines, and hiding them would break repairs. So this is a net with holes, and
docs/THREAT_MODEL.md says so (T36). The values of the repository's own secret files are masked too, wherever they
appear (core/secret_values.py).

The mask keeps the number of lines, so line numbers stay right. The text comes from the repository, so nothing here
may take more than linear time: every repeat is bounded, or has one way to match.
"""

import re

MASK = "[secret removed by ddra]"

# --- private keys, line by line -------------------------------------------------------------------------------------
_MARK = re.compile(r"-----(BEGIN|END) (?:[A-Z0-9]{1,20} ){0,3}PRIVATE KEY(?: BLOCK)?-----")
_RUN = re.compile(r"[A-Za-z0-9+/=]{40,}+")
_ROW_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=\\\"'`, \t\r"
MAX_KEY_CHARS = 40_000  # between a key's two marks; further apart they are not one key
MAX_ROW_CHARS = 400  # a line of a key, with whatever stands before it (`// `, `[err] `, `  12 | `)
MAX_LAST_ROW = 100
MAX_HEADERS = 6  # lines between the first mark and the key's rows (`Proc-Type`, `Hash`, a blank line)


def _runs(text: str) -> list[str]:
    """Base64 of a key: long runs with capitals, small letters and digits. A long name in code has no digits, and a
    long path has more slashes."""
    return [
        run
        for run in _RUN.findall(text)
        if re.search(r"[A-Z]", run) and re.search(r"[a-z]", run) and re.search(r"[0-9]", run)
        if run.count("/") * 10 <= len(run)
    ]


def _material(text: str) -> bool:
    return bool(_runs(text))


def _is_key(between: str) -> bool:
    """Mostly key text, not code that stands between two constants naming the marks."""
    return len(between) <= MAX_KEY_CHARS and sum(map(len, _runs(between))) * 3 >= len(between) > 0


def _row(line: str) -> bool:
    return len(line) <= MAX_ROW_CHARS and _material(line)


def _end_of_open(text: str, at: int, stop: int) -> int:
    """Where a key ends whose second mark is missing: `at` when no key text follows the first mark."""
    line_end = text.find("\n", at, stop)
    line_end = stop if line_end < 0 else line_end
    first = text[at:line_end]
    rest = first.lstrip(_ROW_CHARS + "nr")
    end = line_end - len(rest) if _material(first[: len(first) - len(rest)]) else at
    if rest:  # code goes on after the mark, on the same line
        return end
    headers, here = 0, line_end
    while here < stop:
        nxt = text.find("\n", here + 1, stop)
        nxt = stop if nxt < 0 else nxt
        line = text[here + 1 : nxt]
        if _row(line):
            end = nxt
        elif end > at:
            # The last, shorter row, when the text was cut there.
            return nxt if nxt == len(text) and len(line) <= MAX_LAST_ROW else end
        elif headers == MAX_HEADERS:
            break
        else:
            headers += 1
        here = nxt
    return end


def _start_of_cut(text: str, floor: int, end: int) -> int:
    """Where a key starts whose first mark is missing (the tail of a test's output): `end` when none stands there."""
    line_start = text.rfind("\n", floor, end) + 1 or floor
    last = text[line_start:end]
    kept = last.rstrip(_ROW_CHARS)
    found = _material(last[len(kept) :])
    start = line_start + len(kept)
    if kept and len(last) > MAX_ROW_CHARS:  # one long line: only what stands right before the mark
        return start if found else end
    here = line_start
    while here > floor:
        prev = text.rfind("\n", floor, here - 1) + 1 or floor
        line = text[prev : here - 1]
        if not _row(line):
            if found and prev == 0 and not line.strip(_ROW_CHARS):
                start = 0  # the text was cut inside this row
            break
        found, start, here = True, prev, prev
    return start if found else end


def _key_spans(text: str) -> list[tuple[int, int]]:
    marks = list(_MARK.finditer(text))
    spans: list[tuple[int, int]] = []
    done = 0  # everything before it is decided
    for i, m in enumerate(marks):
        if m.start() < done:
            continue
        after = marks[i + 1] if i + 1 < len(marks) else None
        if m.group(1) == "END":
            start = _start_of_cut(text, done, m.start())
            if start < m.start():
                spans.append((start, m.end()))
            done = m.end()
        elif after is not None and after.group(1) == "END" and _is_key(text[m.end() : after.start()]):
            spans.append((m.start(), after.end()))
            done = after.end()
        else:
            end = _end_of_open(text, m.end(), after.start() if after is not None else len(text))
            if end > m.end():
                spans.append((m.start(), end))
            elif after is not None and after.group(1) == "END":
                end = after.end()  # two constants that name the marks: the second ends no cut-off key
            done = end
    return spans


# --- tokens ---------------------------------------------------------------------------------------------------------
# The prefix of most tokens says enough, whatever stands before it (`\n` in a JSON string, `%20`, a colour code). A
# common one must begin a word, or follow an escape.
_COLOUR = "|".join(rf"(?<=\x1b\[[0-9;]{{{n}}}m)" for n in range(12))  # Python wants a fixed width in each
_START = rf"(?:(?<![A-Za-z0-9-])|(?<=\\[nrt])|(?<=%[0-9A-Fa-f]{{2}})|(?<=\\u[0-9A-Fa-f]{{4}})|{_COLOUR})"
_JWT_PART = r"[A-Za-z0-9_-]{10,8000}+"
# (literals one of which must be in the text, pattern). The literals keep the search over thousands of files fast.
_TOKENS: tuple[tuple[tuple[str, ...], re.Pattern[str]], ...] = (
    (
        ("ghp_", "gho_", "ghu_", "ghs_", "ghr_"),
        re.compile(r"gh[pousr]_(?:[A-Za-z0-9]{30}|[0-9]{1,20}_eyJ)[A-Za-z0-9_.-]*+"),
    ),
    (("github_pat_",), re.compile(r"github_pat_[A-Za-z0-9_]{30,}+")),
    (("glpat-",), re.compile(r"glpat-[A-Za-z0-9_-]{20,}+")),
    (("npm_",), re.compile(r"npm_[A-Za-z0-9]{36}(?![A-Za-z0-9])")),
    (("pypi-",), re.compile(r"pypi-[A-Za-z0-9_-]{50,}+")),
    (("sk-ant-",), re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}+")),
    (("sk-",), re.compile(_START + r"sk-(?:(?:proj|svcacct|or)-[A-Za-z0-9_-]{20,}+|[A-Za-z0-9]{40,}+)")),
    (("k_live_", "k_test_"), re.compile(r"[sr]k_(?:live|test)_[A-Za-z0-9]{16,}+")),
    (("whsec_",), re.compile(r"whsec_[A-Za-z0-9+/=]{24,}+")),
    (("AKIA", "ASIA"), re.compile(_START + r"(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])")),
    (("AIza",), re.compile(r"AIza[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])")),
    (("GOCSPX-",), re.compile(r"GOCSPX-[A-Za-z0-9_-]{20,}+")),
    (("xox", "xapp-"), re.compile(r"(?:xox[abeoprs]|xapp)-[A-Za-z0-9-]{20,}+")),
    (("hooks.slack.com",), re.compile(r"(?<=hooks\.slack\.com/services/)[A-Za-z0-9/]{20,}+")),
    (("SG.",), re.compile(_START + r"SG\.[A-Za-z0-9_-]{16,64}+\.[A-Za-z0-9_-]{32,}+")),
    (("eyJ",), re.compile(_START + rf"eyJ{_JWT_PART}\.eyJ{_JWT_PART}\.[A-Za-z0-9_-]{{20,}}+")),
)
# In `.npmrc`: `//registry.example.com/:_authToken=...`, or `_auth=...` alone. Not `self._password = value` in code.
_NPM = re.compile(
    r"""(?::_(?:authToken|password|auth)|^_auth(?:Token)?)[ \t]{0,9}=[ \t]{0,9}["']?([^\s"'$\\(][^\s"'(]{7,}+)(?!\()""",
    re.MULTILINE,
)
_URL = re.compile(r"""(?<=://)[^\s/:@"'<>`]{0,200}+:([^\s/@"'<>`]{12,1000}+)(?=@)""")


def random_looking(value: str) -> bool:
    """Letters and digits mixed, with no `${...}` or `<...>` placeholder: a made-up word or a host name is not. The
    digits of a URL escape (`%40`) do not count."""
    plain = re.sub(r"%[0-9A-Fa-f]{2}", "", value)
    letters, digits = re.search(r"[A-Za-z]", plain), re.search(r"[0-9]", plain)
    return letters is not None and digits is not None and not re.search(r"[${}<>]", value)


def _generated(token: str) -> bool:
    """A digit, or capitals and small letters both: `sk-or-something-long` in code has neither."""
    both = token.lower() != token and re.search(r"[a-z]{2}", token) is not None
    return both or re.search(r"[0-9]", token) is not None


Spans = list[tuple[int, int]]


def spans(text: str) -> Spans:
    """Where the secrets of a known form stand: (start, end), in order, not overlapping."""
    found: list[tuple[int, int]] = _key_spans(text) if "PRIVATE KEY" in text else []
    for literals, pattern in _TOKENS:
        if any(x in text for x in literals):
            found += [m.span() for m in pattern.finditer(text) if _generated(m.group())]
    if "_auth" in text or "_password" in text:
        found += [m.span(1) for m in _NPM.finditer(text) if _generated(m.group(1))]
    if "://" in text and "@" in text:
        found += [m.span(1) for m in _URL.finditer(text) if random_looking(m.group(1))]
    return joined(found)


def joined(found: Spans) -> Spans:
    joined: Spans = []
    for start, end in sorted(found):
        if joined and start < joined[-1][1]:
            joined[-1] = (joined[-1][0], max(end, joined[-1][1]))
        else:
            joined.append((start, end))
    return joined


def mask(text: str, where: Spans | None = None) -> str:
    """`text` with every span (default: spans(text)) replaced; the line count stays."""
    out: list[str] = []
    at = 0
    for start, end in spans(text) if where is None else where:
        out += [text[at:start], _in_place_of(text, start, end)]
        at = end
    return "".join(out) + text[at:] if out else text


def _in_place_of(text: str, start: int, end: int) -> str:
    return MASK + "\n" * text.count("\n", start, end)


def places(text: str, where: Spans, wanted: str) -> list[int]:
    """Where `wanted` stands in `text`, looked for in the masked text only: a guess at a hidden value finds nothing,
    as any other wrong text does, so the answer tells nothing about it. A match that touches a mask is left out."""
    found: list[int] = []
    masked = mask(text, where)
    shown: list[tuple[int, int, int]] = []  # a visible stretch: its start and end in the masked text, and its shift
    at = here = 0
    for start, end in [*where, (len(text), len(text))]:
        shown.append((here, here + start - at, at - here))
        here += start - at + (len(_in_place_of(text, start, end)) if end > start else 0)
        at = end
    stretch = iter(shown)
    begin, stop, shift = next(stretch)
    pos = masked.find(wanted)
    while pos >= 0:
        while pos >= stop and stop < len(masked):
            begin, stop, shift = next(stretch, (len(masked), len(masked), 0))
        if begin <= pos and pos + len(wanted) <= stop:
            found.append(pos + shift)
        pos = masked.find(wanted, pos + len(wanted))
    return found


CUT_BYTES = 1_900  # the shortest tail the sandbox keeps is 2,000 bytes; a text this long may have been cut
MAX_CUT_WORD = 1_000


def without_cut_word(text: str) -> str:
    """The tail of a long output without its beginning, up to the next space: a token cut in the middle has lost the
    prefix that would show what it is."""
    if len(text.encode(errors="replace")) < CUT_BYTES or text[0].isspace():
        return text
    first = re.search(r"\s", text[:MAX_CUT_WORD])
    if first is not None:
        return text[first.start() :]
    end = re.compile(r"[^A-Za-z0-9_./+=-]").search(text, MAX_CUT_WORD)  # not in the middle of another token
    return text[end.start() :] if end is not None else ""
