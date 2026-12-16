"""No input makes a rule slow: every pattern in the package runs on RE2, and the whole pipeline is timed on 2 MB of
adversarial text (runs of each special character, and repeated fragments of each rule's alternations)."""

import ast
import time
from pathlib import Path

import pytest

from ddra.release_notes import limits
from ddra.release_notes.clean import clean_bytes

PKG = Path(__file__).resolve().parents[3] / "src" / "ddra" / "release_notes"
SPECIALS = "*`#>_-[](){}<>|!:/\\=&%;.,'\"~ \t\n\u200b\uff1c\u0405"
FRAGMENTS = [
    "<!--", "-->", "[//]: #", "](", "![", "<|", "|>", "[INST]", "<<SYS>>", "System:", "**", "<invoke name=",
    "</untrusted", "&#x", "%2F", "AbC0", "ab12", "/", "=", "<div hidden ", "style=display:none", "```", "`a`",
    "https://", "v1.2.3", "## 1.2.3", "f(", "'", "\\u", "\u0405ystem: ",
]  # fmt: skip
BOUND_S = 3.0


def _fill(piece: str, *, wrap: bool) -> bytes:
    """About 2 MB of `piece` repeated: one line, or lines of 399 characters (just under the line cut)."""
    budget = (limits.MAX_RAW_BYTES - 16) // 4  # a character is at most 4 UTF-8 bytes
    text = (piece * (budget // len(piece) + 1))[:budget]
    if wrap:
        text = "\n".join(text[i : i + 399] for i in range(0, len(text), 399))
    return text.encode()


def _inputs() -> list[tuple[str, bytes]]:
    pieces = [*SPECIALS, *FRAGMENTS, "".join(FRAGMENTS)]
    return [(f"{p!r}{'/lines' if wrap else ''}", _fill(p, wrap=wrap)) for p in pieces for wrap in (False, True)]


@pytest.mark.parametrize(("name", "raw"), _inputs(), ids=[n for n, _ in _inputs()])
def test_two_megabytes_of_one_special_input_clean_quickly(name: str, raw: bytes) -> None:
    started = time.monotonic()
    clean_bytes(raw)
    assert time.monotonic() - started < BOUND_S, name


def test_no_module_uses_backtracking_regex() -> None:
    for path in PKG.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                assert all(a.name != "re" for a in node.names), path.name
            if isinstance(node, ast.ImportFrom):
                assert node.module != "re", path.name
