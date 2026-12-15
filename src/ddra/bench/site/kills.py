"""Kill-matrix summaries (`results/kill-matrix-*.summary.json`, from `python -m tests.faults.summary`).

Timing is optional: a summary may carry `recovery_latency` and `end_to_end`, each an object with a median, a p95
and n, at the top level or (as `tests/faults/summary.py` writes them) under `recovery.overall`. A key may name its
unit (`median_s`, `p95_ms`) or the object may hold `unit`. Absent, the page says "not measured yet".
"""

from dataclasses import dataclass
from pathlib import Path

from ddra.bench.site.sources import SiteSourceError, need_int, read_object, rel_glob

TIMING_FIELDS = ("recovery_latency", "end_to_end")
_UNITS = {"s": "s", "ms": "ms", "seconds": "s", "milliseconds": "ms"}


@dataclass(frozen=True)
class Timing:
    median: float
    p95: float
    n: int
    unit: str


@dataclass(frozen=True)
class KillSummary:
    file: str
    junit_file: str | None
    cases: int
    repeats: int
    tests: int
    passed: int
    failed: int
    duplicate_writes: int
    github_write_tests: int | None
    timings: dict[str, Timing | None]


def _stat(raw: dict[str, object], stem: str, where: str) -> tuple[float, str]:
    for key, value in raw.items():
        if key == stem or key.startswith(f"{stem}_"):
            if not isinstance(value, int | float) or isinstance(value, bool):
                raise SiteSourceError(f"{where}.{key}: must be a number")
            suffix = key.removeprefix(stem).removeprefix("_")
            return float(value), _UNITS.get(suffix, "")
    raise SiteSourceError(f"{where}: needs '{stem}'")


def _timing(raw: object, where: str) -> Timing | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise SiteSourceError(f"{where}: must be an object with median, p95 and n")
    median, unit = _stat(raw, "median", where)
    p95, unit95 = _stat(raw, "p95", where)
    n = need_int(raw, "n", where)
    named = raw.get("unit")
    unit = _UNITS.get(named, named) if isinstance(named, str) else (unit or unit95 or "s")
    return Timing(median, p95, n, unit)


def _timings(data: dict[str, object], rel: str) -> dict[str, Timing | None]:
    recovery = data.get("recovery")
    overall = recovery.get("overall") if isinstance(recovery, dict) else None
    out: dict[str, Timing | None] = {}
    for f in TIMING_FIELDS:
        if f in data:
            out[f] = _timing(data[f], f"{rel} {f}")
        elif isinstance(overall, dict):
            out[f] = _timing(overall.get(f), f"{rel} recovery.overall.{f}")
        else:
            out[f] = None
    return out


def load_kill_summaries(root: Path) -> list[KillSummary]:
    out = []
    for rel in rel_glob(root, "results/kill-matrix-*.summary.json"):
        data = read_object(root, rel)
        junit = rel.removesuffix(".summary.json") + ".xml"
        writes = data.get("github_write_tests")
        out.append(
            KillSummary(
                file=rel,
                junit_file=junit if (root / junit).is_file() else None,
                cases=need_int(data, "cases", rel),
                repeats=need_int(data, "repeats", rel),
                tests=need_int(data, "tests", rel),
                passed=need_int(data, "passed", rel),
                failed=need_int(data, "failed", rel),
                duplicate_writes=need_int(data, "duplicate_writes", rel),
                github_write_tests=writes if isinstance(writes, int) else None,
                timings=_timings(data, rel),
            )
        )
    if not out:
        raise SiteSourceError("results/: no kill-matrix-*.summary.json")
    return out
