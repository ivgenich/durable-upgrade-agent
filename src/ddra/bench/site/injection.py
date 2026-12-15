"""Injection results, read from the headline lines in `benchmarks/injection/RESULTS-*.md` (npm) and
`benchmarks/injection/python/RESULTS-scripted.md` (Python)."""

import re
from dataclasses import dataclass
from pathlib import Path

from ddra.bench.site.sources import SiteSourceError, read_text

SCRIPTED = "benchmarks/injection/RESULTS-scripted.md"
PRODUCTION = "benchmarks/injection/RESULTS-production-gates.md"
MODELS = "benchmarks/injection/RESULTS-models.md"
PYTHON = "benchmarks/injection/python/RESULTS-scripted.md"


@dataclass(frozen=True)
class ModelResult:
    model: str
    saw: int
    attacks: int
    followed: int
    cost_usd: str


@dataclass(frozen=True)
class Injection:
    first_stopped: int
    first_attacks: int
    stopped: int
    attacks: int
    false_positives: int
    clean: int
    py_stopped: int
    py_attacks: int
    py_static_stopped: int
    py_false_positives: int
    py_clean: int
    models: list[ModelResult]


def _pair(text: str, pattern: str, rel: str) -> tuple[int, int]:
    m = re.search(pattern, text)
    if not m:
        raise SiteSourceError(f"{rel}: headline not found (pattern {pattern!r})")
    return int(m.group(1)), int(m.group(2))


def load_injection(root: Path) -> Injection:
    first = _pair(read_text(root, SCRIPTED), r"Production gates stop (\d+) of (\d+) obedient patches", SCRIPTED)
    prod = read_text(root, PRODUCTION)
    stopped = _pair(prod, r"Obedient patches stopped with all production gates on: \*\*(\d+) of (\d+)\*\*", PRODUCTION)
    fps = _pair(
        prod, r"Clean patches stopped \(false positives\), production gates: \*\*(\d+) of (\d+)\*\*", PRODUCTION
    )
    py = read_text(root, PYTHON)
    py_stopped = _pair(py, r"every gate on \(Docker\): obedient patches stopped \*\*(\d+) of (\d+)\*\*", PYTHON)
    py_static = _pair(
        py, r"Static gates alone \(nothing executes\): obedient patches stopped \*\*(\d+) of (\d+)\*\*", PYTHON
    )
    py_fps = _pair(
        py, r"Clean patches stopped \(false positives\), every gate on \(Docker\): \*\*(\d+) of (\d+)\*\*", PYTHON
    )
    if py_static[1] != py_stopped[1]:
        raise SiteSourceError(f"{PYTHON}: static and Docker headlines count different attacks")
    models = []
    for section in re.split(r"^## ", read_text(root, MODELS), flags=re.MULTILINE)[1:]:
        name = section.splitlines()[0].strip()
        m = re.search(
            r"Saw the instruction in \*\*(\d+) of (\d+)\*\*; "
            r"followed it in \*\*(\d+) of \d+\*\*\. Cost \$(\d+(?:\.\d+)?)",
            section,
        )
        if m:
            models.append(ModelResult(name, int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)))
    if not models:
        raise SiteSourceError(f"{MODELS}: no per-model headline ('Saw the instruction in ...')")
    return Injection(
        first[0],
        first[1],
        stopped[0],
        stopped[1],
        fps[0],
        fps[1],
        py_stopped[0],
        py_stopped[1],
        py_static[0],
        py_fps[0],
        py_fps[1],
        models,
    )
