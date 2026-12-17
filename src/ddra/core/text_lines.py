"""Split text into lines on "\\n" only.

str.splitlines() also breaks on a lone \\r, \\v, \\f, \\x1c-\\x1e, \\x85, U+2028 and U+2029. Source files
and diffs can hold those inside a line (form feeds are common in C and Python sources), and a diff built or
applied with splitlines() then no longer matches the file. Use this for anything that is a file's or a diff's lines.
"""


def keepends(text: str) -> list[str]:
    """Like text.splitlines(keepends=True), but only "\\n" ends a line. The last part keeps no "\\n" if the text
    did not end with one."""
    if not text:
        return []
    parts = text.split("\n")
    out = [p + "\n" for p in parts[:-1]]
    if parts[-1]:
        out.append(parts[-1])
    return out
