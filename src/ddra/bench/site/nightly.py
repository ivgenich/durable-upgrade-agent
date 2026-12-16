"""The latest nightly kill-matrix summary, read from a folder of the `nightly-results` branch.

`.github/workflows/nightly-kill-matrix.yml` writes one file per night to `results/nightly/<date>-<run id>.json` on
that branch: the `tests/faults/summary.py` summary plus `job_result` (the test job's result) and `commit` (the
commit it ran). The pages workflow fetches that folder and passes it with `ddra-bench site --nightly DIR`. Every
number shown comes from the latest file. The folder comes from another branch, so a bad latest file (or none) does
not stop the page build: `load_or_gap` logs a warning and the page says the summary is not recorded. Links are not
followed: a symbolic link in the folder is skipped.
"""

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from ddra.bench.site.kills import Timing, timings
from ddra.bench.site.sources import SiteSourceError, need_int, read_object

BRANCH_URL = "https://github.com/ivgenich/durable-upgrade-agent/blob/nightly-results/results/nightly/"
_NAME = re.compile(r"(\d{4}-\d{2}-\d{2})-(\d+)\.json")
_COMMIT = re.compile(r"[0-9a-f]{7,40}")
log = logging.getLogger(__name__)
_RESULTS = frozenset({"success", "failure", "cancelled", "skipped"})


@dataclass(frozen=True)
class NightlyRun:
    name: str  # the file name on the branch
    date: str  # the UTC date in the file name
    run_id: int  # the GitHub Actions run id in the file name
    tests: int
    passed: int
    failed: int
    duplicate_writes: int
    job_result: str | None
    commit: str | None
    nights: int  # summary files in the folder
    timings: dict[str, Timing | None]

    @property
    def url(self) -> str:
        return BRANCH_URL + self.name


@dataclass(frozen=True)
class NightlyGap:
    """No usable latest summary: why, for the page."""

    reason: str


def _key(path: Path) -> tuple[str, int]:
    m = _NAME.fullmatch(path.name)
    return (m.group(1), int(m.group(2))) if m else ("", 0)


def load_latest(folder: Path) -> NightlyRun:
    """The newest summary in `folder` by the date, then the run id, in its file name."""
    files = sorted((p for p in folder.glob("*.json") if _NAME.fullmatch(p.name) and not p.is_symlink()), key=_key)
    if not files:
        raise SiteSourceError(f"{folder}: no nightly summary (<date>-<run id>.json)")
    latest = files[-1]
    data = read_object(folder, latest.name)
    date, run_id = _key(latest)
    result = data.get("job_result")
    commit = data.get("commit")
    return NightlyRun(
        name=latest.name,
        date=date,
        run_id=run_id,
        tests=need_int(data, "tests", latest.name),
        passed=need_int(data, "passed", latest.name),
        failed=need_int(data, "failed", latest.name),
        duplicate_writes=need_int(data, "duplicate_writes", latest.name),
        job_result=result if isinstance(result, str) and result in _RESULTS else None,
        commit=commit if isinstance(commit, str) and _COMMIT.fullmatch(commit) else None,
        nights=len(files),
        timings=timings(data, latest.name),
    )


def load_or_gap(folder: Path) -> NightlyRun | NightlyGap:
    """load_latest, or a gap with the reason (logged as a warning) when the folder has no usable latest summary."""
    try:
        return load_latest(folder)
    except SiteSourceError as exc:
        log.warning("nightly summary not used: %s", exc)
        return NightlyGap(str(exc))
