"""Load the real suite: manifest entries -> parsed DepBench tasks (checked against the manifest) or mined PRs ->
built cases."""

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


def load_entry(entry: Entry, *, dataset: Path | None = None, root: Path | None = None) -> RealCase:
    if entry.source == "mined":
        return build_mined(entry, root=root)
    task = load_task(entry.task_id, dataset)
    if drift := check_entry(entry, task):
        raise ManifestDriftError(f"{entry.task_id}: {'; '.join(drift)}")
    return build(task, license_id=entry.license, root=root)


def list_real_cases(suite_dir: Path, *, dataset: Path | None = None, root: Path | None = None) -> list[RealCase]:
    """Every case in `suite_dir`/manifest.json, built (fetching repos on first use), in manifest order."""
    return [load_entry(e, dataset=dataset, root=root) for e in load_manifest(suite_dir).cases]
