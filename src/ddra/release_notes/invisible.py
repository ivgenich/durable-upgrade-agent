"""Invisible, bidi and zero-width characters become visible escapes (`\\u200b`, `\\u202e`, `\\U000e0041`).

The set is `core.hidden_chars` (Unicode categories plus Default_Ignorable_Code_Point), the same one the proposal uses,
so the model and the approver are shown the same escapes. A lone CR becomes LF beforehand: CRLF and CR are line ends.
"""

from ddra.core import hidden_chars


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def escape(text: str) -> tuple[str, int]:
    return hidden_chars.visible(text), hidden_chars.count(text)
