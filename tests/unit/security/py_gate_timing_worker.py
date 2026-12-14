"""Run every Python patch gate on worst-case inputs and print the slowest time. Run as a subprocess by
test_py_gate_timing (the same method as gate_timing_worker for the JS rules)."""

import sys
import time

from ddra.ecosystems.python import requirements
from ddra.security import diff_limits, py_integrity, python_lock

SIZE = 60_000  # characters per input: a quadratic pattern needs many seconds on one
# Fragments that start a match of some rule and then stop it, plus generic separators.
FRAGMENTS = [
    "def test_a(", "def test_a():\n", "except ", "except (", "assert ", "assert x ", "mark.", "mark . ", "skip ",
    "monkeypatch.setattr(", "patch(", "sys.modules", "pytest_", "\n", " ", "\t", "'", '"', '"""', "#", "\\\n",
    "rel=", "os.", "import ", "from ", "if False", "-r ", "--hash=", "x==", "[", "@",
]  # fmt: skip
PREFIXES = ["", "def test_a():\n    ", "assert ", "except "]


def inputs() -> list[str]:
    out = []
    for frag in FRAGMENTS:
        body = frag * (SIZE // len(frag))
        out += [pre + body for pre in PREFIXES]
    out += ["\n".join([frag * (2000 // len(frag))] * (SIZE // 2000)) for frag in FRAGMENTS]
    return out


def main() -> None:
    worst = (0.0, "")
    for i, text in enumerate(inputs()):
        data = text.encode()
        started = time.perf_counter()
        for path in ("tests/test_a.py", "src/app/a.py"):
            py_integrity.check({path: data}, {path: data + b"\nf()\n"}, bumped=["httpx"], modules={"app"})
            diff_limits.check({path: b"x\n"}, {path: data})
        requirements.parse(text)
        python_lock.check_requirements("requirements.txt", "", text)
        took = time.perf_counter() - started
        if took > worst[0]:
            worst = (took, f"input {i}: {text[:40]!r}")
    print(f"{worst[0]:.3f} {worst[1]}")


if __name__ == "__main__":
    main()
