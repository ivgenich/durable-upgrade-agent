"""Prometheus text exposition (format 0.0.4) for a small fixed set of metrics: no client library needed.

Label values are escaped as the format asks (backslash, double quote, newline). A metric with no samples is left
out entirely, so a value that is not known (no heartbeat yet, no delivery yet) is absent rather than zero.
"""

import math
from dataclasses import dataclass, field

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


@dataclass(frozen=True)
class Sample:
    value: float
    labels: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Metric:
    name: str
    kind: str  # "gauge" or "counter"
    help: str
    samples: list[Sample] = field(default_factory=list)


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _number(value: float) -> str:
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return repr(value)


def _line(name: str, s: Sample) -> str:
    if not s.labels:
        return f"{name} {_number(s.value)}"
    labels = ",".join(f'{k}="{_escape(v)}"' for k, v in s.labels)
    return f"{name}{{{labels}}} {_number(s.value)}"


def render(metrics: list[Metric]) -> str:
    lines: list[str] = []
    for m in metrics:
        if not m.samples:
            continue
        lines.append(f"# HELP {m.name} {m.help}")
        lines.append(f"# TYPE {m.name} {m.kind}")
        lines.extend(_line(m.name, s) for s in m.samples)
    return "\n".join(lines) + "\n" if lines else ""


def gauge(name: str, help_text: str, value: float | None) -> Metric:
    """One unlabelled gauge; None leaves it out."""
    return Metric(name, "gauge", help_text, [] if value is None else [Sample(value)])


def counter(name: str, help_text: str, value: float) -> Metric:
    return Metric(name, "counter", help_text, [Sample(value)])


def by_label(name: str, kind: str, help_text: str, label: str, values: dict[str, int]) -> Metric:
    return Metric(name, kind, help_text, [Sample(float(n), ((label, k),)) for k, n in sorted(values.items())])
