"""The Python gates stay linear on adversarial input, like the JS ones (test_gate_timing): they run on the service's
event threads, so one super-linear pattern stalls every run.

R4-14: judged by growth, not by speed. A fixed limit in seconds failed on slow machines (1.17 s measured against a
2.0 s limit on one) while proving nothing about growth. Here each heavy input is timed in CPU time at its full and
at half its size: a linear gate gives a ratio near 2, a quadratic one near 4, on any machine. MAX_RATIO 3 sits
between them. An exponential pattern never finishes, and the subprocess timeout catches it.
"""

import subprocess
import sys
import time
from pathlib import Path

from ddra.security.py_rules import ASSERTION, EGRESS, RULES, STRONG_ASSERTION, TRIVIAL_ASSERTION

WORKER = Path(__file__).with_name("py_gate_timing_worker.py")
MAX_RATIO = 3.0  # time at n over time at n/2: linear about 2 (measured 2.00-2.02), quadratic about 4
TOTAL_S = 300  # the whole worker (measured: about 25 s); generous, it only stops a pattern that never ends
FLOOR_S = 0.02  # a fragment's patterns faster than this at full size are fast at any growth


def test_every_python_gate_grows_linearly_on_worst_case_inputs() -> None:
    done = subprocess.run([sys.executable, str(WORKER)], capture_output=True, text=True, timeout=TOTAL_S, check=True)
    ratio, slowest, which = done.stdout.strip().split(" ", 2)
    assert float(ratio) < MAX_RATIO, f"{which} (slowest input {slowest} s CPU)"


def _patterns_cpu_s(text: str) -> float:
    patterns = [r.pattern for r in RULES] + [ASSERTION, TRIVIAL_ASSERTION, STRONG_ASSERTION, EGRESS]
    started = time.process_time()
    for pattern in patterns:
        pattern.findall(text)
    return time.process_time() - started


def test_the_rule_patterns_are_linear_on_long_lines() -> None:
    # One 200,000-character line per fragment: a backtracking pattern needs minutes here, a linear one milliseconds.
    for fragment in ("def test_a(", "except ", "assert a", "mark.", "x = (", "(", " "):
        text = fragment * (200_000 // len(fragment))
        full = _patterns_cpu_s(text)
        if full < FLOOR_S:
            continue
        half = max(_patterns_cpu_s(text[: len(text) // 2]), 1e-6)
        assert full / half < MAX_RATIO, fragment
