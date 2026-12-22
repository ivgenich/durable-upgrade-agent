"""A picked candidate as a manifest entry (validated before it goes into benchmarks/real/manifest.json)."""

from ddra.bench.real.manifest import CaseSet, Entry
from ddra.bench.real.mined.record import Candidate

TEST_CMD = "npm test"  # the repo's own `test` script, as the service runs it


def entry_from(candidate: Candidate, case_set: CaseSet = "trigger", note: str = "") -> Entry:
    if candidate.status != "picked":
        raise ValueError(f"{candidate.key} was not picked: {candidate.reason}")
    if candidate.lockfile not in ("npm", "yarn", ""):
        raise ValueError(f"{candidate.key} is not an npm or yarn project: {candidate.lockfile}")
    return Entry(
        task_id=candidate.task_id,
        source="mined",
        package=candidate.package,
        old_version=candidate.old_version,
        new_version=candidate.new_version,
        image=candidate.image,
        project_dir=candidate.project_dir,
        package_manager="yarn" if candidate.lockfile == "yarn" else "npm",
        license=candidate.license,
        set=case_set,
        note=note,
        repo_url=f"https://github.com/{candidate.repo}",
        pr=candidate.pr,
        parent_sha=candidate.parent_sha,
        bump_sha=candidate.bump_sha,
        fix_sha=candidate.fix_sha,
        test_cmd=TEST_CMD,
    )


def picked_entries(candidates: list[Candidate]) -> dict[str, Entry]:
    return {c.task_id: entry_from(c) for c in candidates if c.status == "picked"}
