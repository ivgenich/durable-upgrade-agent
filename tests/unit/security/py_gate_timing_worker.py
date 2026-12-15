"""Run every Python patch gate on worst-case inputs and print how their time grows with the input. Run as a
subprocess by test_py_gate_timing.

Each input is timed in CPU time (time.process_time: not wall time, so a busy CI machine does not count) at its full
size; one that takes at least FLOOR_S is timed again at half size. Printed: the largest full/half ratio, the slowest
full-size time, and which input gave the ratio. A linear gate gives a ratio near 2 on any machine; a quadratic one
near 4. Speed alone is not judged: that depends on the machine."""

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


FLOOR_S = 0.05  # below this, timer noise decides the ratio: such an input is fast enough at any growth
RECHECK_ABOVE = 2.4  # a ratio above this is measured again ...
RETRIES = 3  # ... as the best of this many timings at each size


def gates_cpu_s(text: str) -> float:
    data = text.encode()
    started = time.process_time()
    for path in ("tests/test_a.py", "src/app/a.py"):
        py_integrity.check({path: data}, {path: data + b"\nf()\n"}, bumped=["httpx"], modules={"app"})
        diff_limits.check({path: b"x\n"}, {path: data})
    requirements.parse(text)
    python_lock.check_requirements("requirements.txt", "", text)
    return time.process_time() - started


def main() -> None:
    ratio, slowest, which = 0.0, 0.0, "none above the floor"
    for i, text in enumerate(inputs()):
        full = gates_cpu_s(text)
        slowest = max(slowest, full)
        if full < FLOOR_S:
            continue
        half = max(gates_cpu_s(text[: len(text) // 2]), 1e-6)
        if full / half > RECHECK_ABOVE:  # one slow sample (a busy machine) is not growth: best of RETRIES each
            full = min(gates_cpu_s(text) for _ in range(RETRIES))
            half = max(min(gates_cpu_s(text[: len(text) // 2]) for _ in range(RETRIES)), 1e-6)
        if full / half > ratio:
            ratio, which = full / half, f"input {i}: {text[:40]!r}"
    print(f"{ratio:.2f} {slowest:.3f} {which}")


if __name__ == "__main__":
    main()
