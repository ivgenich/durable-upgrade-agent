"""R1/R2 and the regex audit: every gate stays fast on adversarial input. The gates run on the service's event
threads, so one super-linear pattern (H1, R1) stalls every run. A regression shows up as this test timing out."""

import subprocess
import sys
from pathlib import Path

WORKER = Path(__file__).with_name("gate_timing_worker.py")
PER_INPUT_S = 2.0  # worst single input, all gates together (measured: about 0.2 s)
TOTAL_S = 120  # the whole worker (measured: about 20 s); an exponential pattern never finishes


def test_every_gate_is_fast_on_worst_case_inputs(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    done = subprocess.run(
        [sys.executable, str(WORKER), str(tmp_path)], capture_output=True, text=True, timeout=TOTAL_S, check=True
    )
    took, _, which = done.stdout.strip().partition(" ")
    assert float(took) < PER_INPUT_S, which


def test_the_destructured_skip_rule_is_linear() -> None:
    # R2: `{` + `skip ` x 20,000 took 6.9 s in the old `\{[^{}]*\bskip\b[^{}]*\}` rule (quadratic).
    import time

    from ddra.security.js_rules import RULES

    text = "{" + "skip " * 20_000
    started = time.perf_counter()
    for rule in RULES:
        rule.pattern.findall(text)
    assert time.perf_counter() - started < 0.5


def test_the_pending_rule_is_linear_on_blank_runs() -> None:
    # critique.md 3a: `pending\s*\(\s*(?:''|""|``)?\s*\)` split a run of blanks every way (40k blanks: 1.7 s).
    import time

    from ddra.security.js_rules import RULES

    for text in ("pending(" + " " * 80_000 + "x", ";pending(" + "\n" * 80_000 + "x", "it(" + " " * 80_000):
        started = time.perf_counter()
        for rule in RULES:
            rule.pattern.findall(text)
        assert time.perf_counter() - started < 0.5
