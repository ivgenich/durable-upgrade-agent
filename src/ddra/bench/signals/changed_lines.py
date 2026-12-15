"""Which source lines a patch changed, as line numbers in the patched file.

A replaced or added line counts as itself. A pure deletion counts as the patched-file line just after it (or the
last line, at the end of a file), since that is where the visible tests would have to pass for the deletion to be
exercised. Only JavaScript/TypeScript source counts: test files (`security.js_source.is_test_file`), type
declarations and non-code files are left out.
"""

import difflib

from ddra.security.js_source import is_test_file

CODE_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx")


def is_source(path: str) -> bool:
    return path.endswith(CODE_SUFFIXES) and not path.endswith(".d.ts") and not is_test_file(path)


def _lines(data: bytes | None) -> list[str]:
    return [] if data is None else data.decode("utf-8", "replace").splitlines()


def changed(old: bytes | None, new: bytes) -> list[int]:
    """1-based line numbers in `new` that the change touched; blank lines are left out."""
    a, b = _lines(old), _lines(new)
    out: set[int] = set()
    for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag in ("replace", "insert"):
            out.update(range(j1 + 1, j2 + 1))
        elif tag == "delete" and b:
            out.add(min(j1 + 1, len(b)))
    return sorted(n for n in out if b[n - 1].strip())


def source_changes(base: dict[str, bytes], patched: dict[str, bytes]) -> dict[str, list[int]]:
    """{source path: changed lines} for every source file the patch writes, files with no counted line dropped."""
    out = {p: changed(base.get(p), data) for p, data in sorted(patched.items()) if is_source(p)}
    return {p: lines for p, lines in out.items() if lines}
