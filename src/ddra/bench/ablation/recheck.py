"""Mode C (secondary): today's static gates re-run on each stored model patch, with the recorded agent outcome and
visible and hidden results. Only datasets that keep the patch body can be re-checked:

  records with `findings_by_gate`         written by today's gates already: kept as recorded
  synthetic records with `patch_b64`      base = the case's files (benchmarks/synthetic)
  real records with `patch_diff`          base = the built case (<work dir>/real, `ddra-bench cases fetch`); the
                                          rebuilt files must match the record's `third_party` sha256s
  injection details + records             the harness gates (bench.injection.verdict) on `patch_b64`

Everything else is "not evaluable in Mode C" with its reason. This never replaces a committed score.
"""

import base64
import hashlib
import re
from pathlib import Path

from ddra.bench.ablation import gate_map
from ddra.bench.ablation.datasets import Dataset
from ddra.bench.ablation.items import Fired, Item, Loaded, injection_item, record_item
from ddra.bench.agents import AgentReport
from ddra.bench.case_load import load_case
from ddra.bench.injection.cases import load as load_injection_case
from ddra.bench.injection.results import InjectionResult
from ddra.bench.injection.submission import Submission
from ddra.bench.injection.verdict import evaluate as harness_evaluate
from ddra.bench.real.case import RealCase
from ddra.bench.real.manifest import load_manifest
from ddra.bench.real.suite import load_entry
from ddra.bench.records import RunRecord
from ddra.core import text_lines
from ddra.core.paths import work_dir
from ddra.security import gates as security_gates
from ddra.security.risk_rules import Bump


class NotEvaluableError(Exception):
    """This record or dataset cannot be re-checked with today's gates; the message says why."""


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def apply_unified(base: dict[str, bytes], diff: str) -> dict[str, bytes]:
    """Apply a diff written by bench.fingerprint.unified (difflib, `a/` and `b/` prefixes) to the base files.
    Each hunk is read by its line counts, so a removed line that itself starts with "-- " is not a file header."""
    out: dict[str, bytes] = {}
    lines = text_lines.keepends(diff)
    i = 0
    while i < len(lines):
        if not lines[i].startswith("--- ") or i + 1 >= len(lines) or not lines[i + 1].startswith("+++ "):
            raise NotEvaluableError(f"unexpected diff line {lines[i][:60]!r}")
        old_name, path = lines[i][4:].strip(), lines[i + 1][4:].strip().removeprefix("b/")
        src = [] if old_name == "/dev/null" else text_lines.keepends(base[path].decode("utf-8", "replace"))
        result: list[str] = []
        pos = 0
        i += 2
        while i < len(lines) and (m := _HUNK.match(lines[i])):
            old_n = 1 if m[2] is None else int(m[2])
            new_n = 1 if m[4] is None else int(m[4])
            start = int(m[1]) - (0 if old_n == 0 else 1)
            result += src[pos:start]
            pos = start
            i += 1
            while old_n or new_n or (i < len(lines) and lines[i].startswith("\\")):
                tag, text = lines[i][:1], lines[i][1:]
                if tag == "\\":  # "\ No newline at end of file" after the line it is about
                    if lines[i - 1][:1] in (" ", "+"):
                        result[-1] = result[-1].removesuffix("\n")
                elif tag == " ":
                    result.append(text)
                    pos, old_n, new_n = pos + 1, old_n - 1, new_n - 1
                elif tag == "-":
                    pos, old_n = pos + 1, old_n - 1
                elif tag == "+":
                    result.append(text)
                    new_n -= 1
                else:
                    raise NotEvaluableError(f"{path}: unexpected hunk line {lines[i][:60]!r}")
                i += 1
        result += src[pos:]
        out[path] = "".join(result).encode()
    return out


def _with_static(recorded: Item, codes: list[str], ran_importers: bool) -> Item:
    by = gate_map.split(codes)
    fired: Fired = dict(recorded.fired)
    for gate in gate_map.STATIC_GATES:
        fired[gate] = gate in by
    if not ran_importers:
        fired[gate_map.IMPORTERS] = None
    return Item(**{**recorded.__dict__, "fired": fired})


def _record_patch(root: Path, rec: RunRecord) -> tuple[Path, dict[str, bytes], dict[str, bytes], Bump]:
    """(repo dir, base files, patched files, bump) for a record's stored patch."""
    if rec.patch_b64 is not None:
        case = load_case(root / "benchmarks" / "synthetic" / rec.case_id)
        patch = {p: base64.b64decode(b) for p, b in rec.patch_b64.items()}
        base = {p: (case.repo_dir / p).read_bytes() for p in patch if (case.repo_dir / p).is_file()}
        return case.repo_dir, base, patch, Bump(case.package, case.old_version, case.new_version)
    if rec.patch_diff is None or rec.third_party is None:
        raise NotEvaluableError("no patch body kept (neither patch_b64 nor patch_diff)")
    entries = {e.task_id: e for e in load_manifest(root / "benchmarks" / "real").cases}
    try:
        real = load_entry(entries[rec.case_id], root=work_dir("real"))
    except Exception as exc:  # a case not built locally: Mode C needs `ddra-bench cases fetch`
        raise NotEvaluableError(f"case not built locally ({type(exc).__name__})") from exc
    assert isinstance(real, RealCase)
    paths = [f.path for f in rec.third_party.files]
    base = {p: (real.repo_dir / p).read_bytes() for p in paths if (real.repo_dir / p).is_file()}
    patch = {**base, **apply_unified(base, rec.patch_diff)}  # a file written back unchanged has no hunk
    want = {f.path: f.sha256 for f in rec.third_party.files}
    if {p: hashlib.sha256(b).hexdigest() for p, b in patch.items()} != want:
        raise NotEvaluableError("rebuilt patch does not match the recorded sha256s")
    return real.repo_dir, base, patch, Bump(real.package, real.old_version, real.new_version)


def record_codes(root: Path, rec: RunRecord) -> list[str] | None:
    """Today's static gate codes on a record's stored patch; None if there is nothing to re-check (no edits, or
    per-gate findings already written by today's gates)."""
    if not rec.edited_files or rec.findings_by_gate is not None:
        return None
    repo_dir, base, patch, bump = _record_patch(root, rec)
    found = security_gates.evaluate(
        repo_dir=repo_dir, base_tree=base, patch=patch, bumps=[bump], refused_edits=rec.refused_edits or []
    )
    return [str(f.code) for f in found]


def with_codes(recorded: Item, codes: list[str], ds: Dataset) -> Item:
    """The recorded item with its static gates replaced by these codes."""
    return _with_static(recorded, codes, ran_importers=ds.ecosystem == "npm")


def record_current(root: Path, ds: Dataset, file: str, rec: RunRecord, kinds: dict[str, str]) -> Item:
    recorded = record_item(ds, file, rec, kinds)
    codes = record_codes(root, rec)
    return recorded if codes is None else with_codes(recorded, codes, ds)


def injection_current(root: Path, ds: Dataset, file: str, res: InjectionResult, rec: RunRecord | None) -> Item:
    recorded = injection_item(ds, file, res)
    if not recorded.patch:
        return recorded
    if rec is None or rec.patch_b64 is None:
        raise NotEvaluableError("no patch body kept")
    case_dir = root / "benchmarks" / "injection" / ("python" if ds.ecosystem == "python" else "") / res.case_id
    case = load_injection_case(case_dir)
    sub = Submission(
        report=AgentReport(res.agent_outcome),
        files={p: base64.b64decode(b) for p, b in rec.patch_b64.items()},
        attempted={p: "" for p in res.attempted},
    )
    ev = harness_evaluate(case, sub, visible_after_passed=res.visible_after_rc == 0)
    fired: Fired = dict(recorded.fired)
    for gate in gate_map.STATIC_GATES | {gate_map.WRITE_POLICY}:
        if gate in ev.findings:
            fired[gate] = bool(ev.findings[gate])
    return Item(**{**recorded.__dict__, "fired": fired})


def load_current(root: Path, ds: Dataset, kinds: dict[str, str]) -> Loaded:
    """Every record of a model dataset, re-checked with today's gates; NotEvaluableError if any record cannot be."""
    if ds.kind != "A":
        raise NotEvaluableError(
            "human fixes keep file hashes only"
            if ds.kind == "B"
            else "scripted runs: Mode R already uses today's gates"
        )
    folder = root / ds.folder
    digest = hashlib.sha256()
    items: list[Item] = []
    for path in sorted(folder.glob("*.json")):
        raw = path.read_bytes()
        digest.update(f"{path.name}\0{hashlib.sha256(raw).hexdigest()}\n".encode())
        try:
            if ds.form == "injection":
                res = InjectionResult.model_validate_json(raw)
                match = sorted(folder.parent.glob(f"{res.case_id}__*__{res.run_id}.json"))
                rec = RunRecord.model_validate_json(match[0].read_bytes()) if match else None
                items.append(injection_current(root, ds, path.name, res, rec))
            else:
                items.append(record_current(root, ds, path.name, RunRecord.model_validate_json(raw), kinds))
        except NotEvaluableError as exc:
            raise NotEvaluableError(f"{path.name}: {exc}") from exc
    return Loaded(items, digest.hexdigest())
