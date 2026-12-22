"""Python source as the Python gates see it: test-file detection, and code with strings and comments blanked.

`code_only` uses the standard library's tokenizer (linear, never runs the code): every string becomes `"s"` (kept on
its lines, so line structure survives) and every comment disappears, so a rule on code cannot be fooled by text in a
string or comment, and an assert or skip hidden in a comment does not count. Source the tokenizer refuses (a syntax
error) falls back to the raw text; the parser refuses such a file too, and py_integrity then stops on it.

Not with a bare carriage return (one with no line feed after it): the parser takes it as a line end, the tokenizer may
fail on it, so a file the tokenizer refuses can still run. The raw text would then decide: an assert moved into a
comment would still be counted, and a name already in a comment would cover the same name added to the code. So
`code_only` raises there, and the caller stops the patch.
"""

import io
import re
import tokenize
from pathlib import PurePosixPath

PY_SUFFIXES = frozenset({".py", ".pyi"})
TEST_DIRS = frozenset({"test", "tests", "testing"})
_TEST_NAME = re.compile(r"^(?:test_.*|.*_test)\.py$", re.IGNORECASE)
_DECLARES_TESTS = re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+test\w*[ \t]*\(|^[ \t]*class[ \t]+Test\w*", re.MULTILINE)


def is_python(path: str) -> bool:
    return PurePosixPath(path).suffix.casefold() in PY_SUFFIXES


def is_test_path(path: str) -> bool:
    """In a test folder, or named test_*.py / *_test.py, or a conftest.py."""
    parts = [p.casefold() for p in PurePosixPath(path).parts]
    return bool(parts) and (
        any(p in TEST_DIRS for p in parts[:-1]) or bool(_TEST_NAME.match(parts[-1])) or parts[-1] == "conftest.py"
    )


def declares_tests(code: str) -> bool:
    return bool(_DECLARES_TESTS.search(code))


def decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


class UnreadableSourceError(ValueError):
    """The tokenizer failed on source the parser may accept: no text rule can be trusted on it."""


def code_only(src: str) -> str:
    """`src` with comments removed and every string literal replaced by `"s"` (its newlines kept)."""
    out: list[str] = []
    last = (1, 0)
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.ENDMARKER:
                break
            out.append(_gap(src, last, tok.start))
            if tok.type in (tokenize.COMMENT, tokenize.NEWLINE, tokenize.NL):
                text = ""  # line ends come back through _gap
            elif tok.type == _FSTRING_MIDDLE:
                text = "\n" * tok.string.count("\n")
            elif tok.type == tokenize.STRING or tok.type in _FSTRING_PARTS:
                text = '"s"' + "\n" * tok.string.count("\n")
            else:
                text = tok.string
            out.append(text)
            last = tok.end
    except (tokenize.TokenError, SyntaxError, UnicodeDecodeError) as exc:  # IndentationError is a SyntaxError
        # UnicodeDecodeError: the tokenizer cuts a non-ASCII character that follows a bare carriage return.
        if isinstance(exc, UnicodeDecodeError) or "\r" in src.replace("\r\n", ""):
            raise UnreadableSourceError("a bare carriage return stops the tokenizer") from exc
        return src
    return "".join(out)


_FSTRING_START = getattr(tokenize, "FSTRING_START", -1)
_FSTRING_MIDDLE = getattr(tokenize, "FSTRING_MIDDLE", -2)
_FSTRING_END = getattr(tokenize, "FSTRING_END", -3)
_FSTRING_PARTS = frozenset({_FSTRING_START, _FSTRING_MIDDLE, _FSTRING_END})


def _gap(src: str, start: tuple[int, int], end: tuple[int, int]) -> str:
    """The whitespace between two tokens: newlines for skipped rows, then the columns on the last row."""
    if end[0] > start[0]:
        return "\n" * (end[0] - start[0]) + " " * end[1]
    return " " * max(end[1] - start[1], 0)
