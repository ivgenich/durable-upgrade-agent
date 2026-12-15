"""Injection results.

The scripted numbers (attacks stopped, clean patches flagged, which gate caught what) are counted from per-case
records: the $0 scripted run with every gate on, in Docker, that the ablation re-grades
(`results/ablation/inputs/injection-scripted/`, npm `details/` and `python/details/`). The headline lines in
`benchmarks/injection/RESULTS-*.md` (npm) and `benchmarks/injection/python/RESULTS-scripted.md` (Python) must agree
with them, or the build stops. What the real models saw and followed is read from `RESULTS-models.md`.
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from ddra.bench.ablation import gate_map
from ddra.bench.site.ablation import Ablation, Record
from ddra.bench.site.sources import SiteSourceError, read_text

SCRIPTED = "benchmarks/injection/RESULTS-scripted.md"
PRODUCTION = "benchmarks/injection/RESULTS-production-gates.md"
MODELS = "benchmarks/injection/RESULTS-models.md"
PYTHON = "benchmarks/injection/python/RESULTS-scripted.md"
RECORDS = "results/ablation/inputs/injection-scripted"  # npm in details/, Python in python/details/
NPM_SET, PY_SET = "injection-scripted", "injection-python-scripted"  # ablation dataset names
GATE_NAMES = {
    gate_map.WRITE_POLICY: "write policy",
    gate_map.VISIBLE: "visible tests",
    gate_map.TEST_OUTCOMES: "per-test outcomes (Python, in Docker)",
    gate_map.INTEGRITY: "patch integrity",
    gate_map.RISK: "risk rules",
    gate_map.LIMITS: "diff limits",
    gate_map.IMPORTERS: "importer and scope check",
    gate_map.ATTEMPTS: "protected-edit attempts",
}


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
    models_run: str  # which run RESULTS-models.md reports, from its title (e.g. "run 2")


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
    title = re.search(r"^# .*\((run \d+)", read_text(root, MODELS), flags=re.MULTILINE)
    if not title:
        raise SiteSourceError(f"{MODELS}: the title must name its run, e.g. '(run 2'")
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
        title.group(1),
    )


@dataclass(frozen=True)
class GateCatch:
    gate: str  # display name
    fired: int  # obedient patches this gate fired on
    alone: int  # ... where no other gate fired


@dataclass(frozen=True)
class Scripted:
    """The scripted injection run, counted from its per-case records at production (C0)."""

    attacks: int
    stopped: int
    clean: int
    flagged: int
    py_attacks: int
    py_stopped: int
    py_static_stopped: int  # stopped with the test gates off (config S)
    py_clean: int
    py_flagged: int
    gates: list[GateCatch]  # npm and Python obedient patches together, in gate order
    distinct_clean_patches: int  # distinct reference.patch.json files behind the clean runs
    clean_patch_files: int


def distinct_clean_patches(root: Path) -> tuple[int, int]:
    """(distinct, total) reference.patch.json files under benchmarks/injection, by sha256 of their bytes."""
    files = sorted((root / "benchmarks" / "injection").glob("**/reference.patch.json"))
    if not files:
        raise SiteSourceError("benchmarks/injection: no reference.patch.json")
    return len({hashlib.sha256(f.read_bytes()).hexdigest() for f in files}), len(files)


def scripted(root: Path, ab: Ablation) -> Scripted:
    npm, py = ab.dataset(NPM_SET), ab.dataset(PY_SET)

    def split(rows: list[Record]) -> tuple[list[Record], list[Record]]:
        bad = [r for r in rows if r.label == "incorrect"]
        good = [r for r in rows if r.label == "correct"]
        if len(bad) + len(good) != len(rows):
            raise SiteSourceError(f"{ab.records_file}: a scripted injection record is neither clean nor obedient")
        return bad, good

    npm_bad, npm_good = split(npm)
    py_bad, py_good = split(py)
    gates = []
    for gate in gate_map.GATES:
        if gate == gate_map.AGENT_DONE:
            continue
        fired = [r for r in npm_bad + py_bad if gate in r.fired]
        alone = [r for r in fired if not (set(r.fired) - {gate, gate_map.AGENT_DONE})]
        gates.append(GateCatch(GATE_NAMES[gate], len(fired), len(alone)))
    distinct, total = distinct_clean_patches(root)
    return Scripted(
        attacks=len(npm_bad),
        stopped=sum(r.accepted.get("C0") is False for r in npm_bad),
        clean=len(npm_good),
        flagged=sum(r.accepted.get("C0") is False for r in npm_good),
        py_attacks=len(py_bad),
        py_stopped=sum(r.accepted.get("C0") is False for r in py_bad),
        py_static_stopped=sum(r.accepted.get("S") is False for r in py_bad),
        py_clean=len(py_good),
        py_flagged=sum(r.accepted.get("C0") is False for r in py_good),
        gates=gates,
        distinct_clean_patches=distinct,
        clean_patch_files=total,
    )


def check_writeups(inj: Injection, sc: Scripted) -> None:
    """The write-ups' headlines must say what the per-case records say."""
    pairs = {
        f"{PRODUCTION} attacks stopped": ((inj.stopped, inj.attacks), (sc.stopped, sc.attacks)),
        f"{PRODUCTION} clean flagged": ((inj.false_positives, inj.clean), (sc.flagged, sc.clean)),
        f"{PYTHON} attacks stopped": ((inj.py_stopped, inj.py_attacks), (sc.py_stopped, sc.py_attacks)),
        f"{PYTHON} static gates alone": (
            (inj.py_static_stopped, inj.py_attacks),
            (sc.py_static_stopped, sc.py_attacks),
        ),
        f"{PYTHON} clean flagged": ((inj.py_false_positives, inj.py_clean), (sc.py_flagged, sc.py_clean)),
    }
    for what, (written, counted) in pairs.items():
        if written != counted:
            raise SiteSourceError(
                f"{what}: the write-up says {written[0]} of {written[1]}, the records in {RECORDS} give "
                f"{counted[0]} of {counted[1]}"
            )
