"""The Python gates stay fast on adversarial input, like the JS ones (test_gate_timing): they run on the service's
event threads, so one super-linear pattern stalls every run. A regression shows up as this test timing out."""

import subprocess
import sys
import time
from pathlib import Path

from ddra.security.py_rules import ASSERTION, EGRESS, RULES, STRONG_ASSERTION, TRIVIAL_ASSERTION

WORKER = Path(__file__).with_name("py_gate_timing_worker.py")
PER_INPUT_S = 2.0
TOTAL_S = 180


def test_every_python_gate_is_fast_on_worst_case_inputs() -> None:
    done = subprocess.run([sys.executable, str(WORKER)], capture_output=True, text=True, timeout=TOTAL_S, check=True)
    took, _, which = done.stdout.strip().partition(" ")
    assert float(took) < PER_INPUT_S, which


def test_the_rule_patterns_are_linear_on_long_lines() -> None:
    # One 200,000-character line per fragment: a backtracking pattern needs minutes here, a linear one milliseconds.
    patterns = [r.pattern for r in RULES] + [ASSERTION, TRIVIAL_ASSERTION, STRONG_ASSERTION, EGRESS]
    for fragment in ("def test_a(", "except ", "assert a", "mark.", "x = (", "(", " "):
        text = fragment * (200_000 // len(fragment))
        started = time.perf_counter()
        for pattern in patterns:
            pattern.findall(text)
        assert time.perf_counter() - started < 1.0, fragment
