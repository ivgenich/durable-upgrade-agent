"""Run every patch gate on worst-case inputs and print the slowest time. Run as a subprocess by test_gate_timing."""

import sys
import time
from pathlib import Path

from ddra.security import diff_limits, importers, patch_integrity
from ddra.security.js_source import code_only, has_test_calls

SIZE = 60_000  # characters per input (30 lines of 2,000): a quadratic pattern needs ~30 s on one
# Fragments that drove a pattern super-linear (R1, R2 and the audit), plus generic separators.
FRAGMENTS = [
    "/**/", "{skip ", "skip ", "it.", "it . ", "assert.", "assert . ", "catch \n", "catch ", "\n", " ", "\t",
    "require(", "import(", "(/[", "`${", "${`", "'", "/", "*", "it(", "expect(", "x = ", "a,", "{", "process ",
    "globalThis ", "if (0 > ", "describe.each(", "  ;", " " * 39 + ";",
    # R2-02..04: test-call options, quoted keys, pending() (a quadratic first draft, critique.md 3a)
    "pending(", "pending( ", ";pending(", "it('', {", "it(a, {", ", ", "'skip'", "{'skip' ", "({ ", "process.on(",
]  # fmt: skip
PREFIXES = ["", "require(", "it(", "x = "]


def inputs() -> list[str]:
    out = []
    for frag in FRAGMENTS:
        body = frag * (SIZE // len(frag))
        out += [pre + body for pre in PREFIXES]
    # 2,000-character lines of each fragment, many lines
    out += ["\n".join([frag * (2000 // len(frag))] * (SIZE // 2000)) for frag in FRAGMENTS]
    return out


def main(repo: Path) -> None:
    worst = (0.0, "")
    for i, text in enumerate(inputs()):
        data = text.encode()
        started = time.perf_counter()
        for path in ("test/a.test.js", "src/a.js"):
            patch_integrity.check({path: data}, {path: data + b"\nf();\n"})
            diff_limits.check({path: b"x\n"}, {path: data})
        has_test_calls(code_only(text))
        (repo / "src" / "a.js").write_bytes(data)
        importers.check(repo, set(), ["lodash"])
        took = time.perf_counter() - started
        if took > worst[0]:
            worst = (took, f"input {i}: {text[:40]!r}")
    print(f"{worst[0]:.3f} {worst[1]}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
