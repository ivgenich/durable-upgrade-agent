"""Load the real suite: manifest entries -> parsed DepBench tasks (checked against the manifest) or mined PRs ->
built cases."""

from collections.abc import Collection
from pathlib import Path

from ddra.bench.real.build import build
from ddra.bench.real.case import RealCase
from ddra.bench.real.depbench import DepbenchTask, load_task
from ddra.bench.real.manifest import Entry, load_manifest
from ddra.bench.real.mined.build import build_mined


class ManifestDriftError(ValueError):
    """The DepBench dataset no longer matches what the manifest recorded (another revision, or edited)."""


def check_entry(entry: Entry, task: DepbenchTask) -> list[str]:
    """Differences between the manifest's expected properties and what the dataset says."""
    actual = {
        "package": task.package,
        "old_version": task.old_version,
        "new_version": task.new_version,
        "image": task.image,
        "project_dir": task.project_dir,
        "package_manager": task.package_manager,
    }
    return [f"{k}: manifest {getattr(entry, k)!r}, dataset {v!r}" for k, v in actual.items() if getattr(entry, k) != v]


def check_hidden(entry: Entry, case: RealCase) -> RealCase:
    """The manifest's `hidden_tests` must say whether the built case has hidden test files."""
    has = bool(case.hidden_files)
    if entry.hidden_tests is not None and entry.hidden_tests != has:
        raise ManifestDriftError(f"{entry.task_id}: hidden_tests: manifest {entry.hidden_tests}, built case {has}")
    return case


def load_entry(entry: Entry, *, dataset: Path | None = None, root: Path | None = None) -> RealCase:
    if entry.source == "mined":
        return check_hidden(entry, build_mined(entry, root=root))
    task = load_task(entry.task_id, dataset)
    if drift := check_entry(entry, task):
        raise ManifestDriftError(f"{entry.task_id}: {'; '.join(drift)}")
    return check_hidden(entry, build(task, license_id=entry.license, root=root))


def list_real_cases(
    suite_dir: Path,
    only: Collection[str] | None = None,
    *,
    dataset: Path | None = None,
    root: Path | None = None,
) -> list[RealCase]:
    """The cases in `suite_dir`/manifest.json (only those named in `only`, if given), built (fetching repos that are not
    built yet), in manifest order. It filters before it builds: a mined-only run needs no DepBench case (RB-08)."""
    entries = [e for e in load_manifest(suite_dir).cases if only is None or e.task_id in only]
    return [load_entry(e, dataset=dataset, root=root) for e in entries]
