"""`ddra-bench cases validate --suite real/python`: validate the mined cases of benchmarks/real/python/manifest.json
(mined_cli), then screen every DepBench pip task, validate the in-scope ones in the sandbox, and check the DepBench
part of the manifest (or with --write-manifest, write it; the mined part is kept).

Network: GitHub (the pinned commit, hardened git) and PyPI (install, inside the sandbox only). No model calls.
"""

import json
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ddra.bench.python import mined_cli, real, real_validate
from ddra.bench.python.mined_entry import MinedEntry
from ddra.bench.real import depbench_source
from ddra.bench.real.case import RealCase
from ddra.bench.real.depbench import TaskError
from ddra.bench.real.git_fetch import GitError
from ddra.bench.real.manifest import MANIFEST, Rejected, Source
from ddra.bench.real.mined.python.build import build as build_mined
from ddra.core.paths import work_dir

SOURCE = Source(
    dataset="DepBench (harbor task format), pip tasks",
    archive_sha256=depbench_source.ARCHIVE_SHA256,
    url=depbench_source.archive_url(),
    revision=depbench_source.REVISION,
    citation=depbench_source.CITATION,
    licence_note=depbench_source.LICENCE_NOTE,
)


class Entry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    task_id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    package: str
    old_version: str
    new_version: str
    python: str = Field(pattern=r"^3\.1[1234]$")
    note: str = ""


class Manifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["1"]
    source: Source
    cases: list[Entry]  # DepBench tasks
    mined: list[MinedEntry] = []  # from public bot PRs (docs/PLAN-python-cases.md)
    rejected: list[Rejected] = []


def list_cases(suite_dir: Path, only: Collection[str] | None = None) -> list[RealCase]:
    """The manifest's cases (only those named in `only`, if given), built (fetching each pinned repo not built yet):
    `ddra-bench run --suite real/python`."""
    manifest = Manifest.model_validate_json((suite_dir / MANIFEST).read_text(encoding="utf-8"))
    root = work_dir("real-python")
    ids = [e.task_id for e in manifest.cases if only is None or e.task_id in only]
    cases = [real.build(real.fetch(real.load(task_id), root), root) for task_id in ids]
    return cases + [build_mined(e, root) for e in manifest.mined if only is None or e.task_id in only]


def check_task(task_id: str, work: Path) -> Entry | Rejected:
    try:
        task = real.load(task_id)
        pt = real.fetch(task, work_dir("real-python"))
        if reasons := real.screen(task, pt.base):
            return Rejected(task_id=task_id, reason="out of scope: " + "; ".join(reasons))
        case = real.build(pt, work_dir("real-python"))
        if findings := real.lock_findings(case, pt.base):
            return Rejected(task_id=task_id, reason="preflight refuses the bump: " + "; ".join(findings))
        result = real_validate.validate(case, work=work)
    except (TaskError, GitError, real.OutOfScopeError) as exc:
        return Rejected(task_id=task_id, reason=f"{type(exc).__name__}: {exc}"[:600])
    if result.problems:
        return Rejected(task_id=task_id, reason="sandbox validation: " + "; ".join(result.problems)[:600])
    return Entry(
        task_id=task_id,
        package=case.package,
        old_version=case.old_version,
        new_version=case.new_version,
        python=case.image.removeprefix("python:"),
    )


def _recorded(path: Path) -> Manifest | None:
    return Manifest.model_validate_json(path.read_text(encoding="utf-8")) if path.is_file() else None


def main(suite_dir: Path, ids: list[str] | None, *, write: bool = False, repeats: int = 1, platform: str = "") -> int:
    recorded = _recorded(suite_dir / MANIFEST)
    mined = recorded.mined if recorded else []
    mined_ids = [i for i in ids if mined_cli.is_mined(i)] if ids else [] if write else [e.task_id for e in mined]
    bad = mined_cli.main(mined, mined_ids, repeats=repeats, platform=platform) if mined_ids else 0
    depbench = [i for i in ids if not mined_cli.is_mined(i)] if ids else None
    return bad if depbench == [] else max(bad, _depbench(suite_dir, recorded, depbench, write=write))


def _depbench(suite_dir: Path, recorded: Manifest | None, ids: list[str] | None, *, write: bool) -> int:
    work = work_dir("real-python", "validation")
    work.mkdir(parents=True, exist_ok=True)
    rows = [check_task(t, work) for t in ids or real.task_ids()]
    for r in rows:
        print(f"{'OK  ' if isinstance(r, Entry) else 'OUT '} {r.task_id}" + (
            f"\n     {r.reason}" if isinstance(r, Rejected) else ""), flush=True)  # fmt: skip
    found = Manifest(
        schema_version="1",
        source=SOURCE,
        cases=[r for r in rows if isinstance(r, Entry)],
        mined=recorded.mined if recorded else [],
        rejected=[r for r in rows if isinstance(r, Rejected)]
        + [r for r in (recorded.rejected if recorded else []) if r.source == "mined"],
    )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (work / f"{stamp}.json").write_text(found.model_dump_json(indent=1) + "\n", encoding="utf-8")
    path = suite_dir / MANIFEST
    if write:
        suite_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(found.model_dump(), indent=2) + "\n", encoding="utf-8")
        print(f"wrote {path}")
        return 0
    if ids is None and recorded is not None:
        same = {e.task_id for e in recorded.cases} == {e.task_id for e in found.cases}
        print("manifest matches" if same else f"manifest differs from this run: see {work / stamp}.json")
        return 0 if same else 1
    return 0
