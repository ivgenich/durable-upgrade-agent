"""Run the visible tests of each patched tree once more, with coverage on, in the bench's hardened sandbox.

One install per case (the bench's `checks.install_run`: deps volume, the egress proxy to the npm registry only),
then one check per patch (`checks.run_check`: tmpfs work area, `--network none`). Right after the install, the
bumped package's changelog is copied out of the node_modules snapshot for the release-notes signal
(`release_notes.extract_from_snapshot`); the snapshot itself is deleted with the run. Results are appended to a
JSON-lines file, one line per patch, so an interrupted run resumes where it stopped.
"""

import json
import re
import secrets
import shutil
from collections.abc import Callable
from pathlib import Path

from ddra.bench.real.case import RealCase
from ddra.bench.signals import coverage_cmd, release_notes
from ddra.bench.signals.changed_lines import source_changes
from ddra.bench.signals.patches import Patch
from ddra.core.images import NODE_IMAGE, TEST_CMD
from ddra.sandbox import check_limits, checks
from ddra.sandbox.canonical_tree import CanonicalTree

OUTPUT_LIMIT = 60_000


def key(p: Patch) -> str:
    return f"{p.dataset}/{p.file}"


def _image_and_cmd(case_id: str, real: dict[str, RealCase]) -> tuple[str, str, int | None]:
    if case_id in real:
        c = real[case_id]
        return c.image, c.test_cmd, check_limits.REAL_SUITE_WORK_BYTES
    return NODE_IMAGE, TEST_CMD, None


def _tree(repo_dir: Path, patched: dict[str, bytes]) -> CanonicalTree:
    tree = CanonicalTree.from_dir(repo_dir)
    for path, data in patched.items():
        tree.write(path, data, before_sha256=tree.base_sha256(path))
    return tree


_WORKSPACE = re.compile(r"^npm (?:run )?test -w (\S+)$")


def _scripts(pkg: Path) -> dict[str, str]:
    return dict(json.loads(pkg.read_text(encoding="utf-8")).get("scripts", {})) if pkg.is_file() else {}


def _runner(repo_dir: Path, test_cmd: str) -> tuple[coverage_cmd.Runner, str, str]:
    """(runner, command, workspace prefix). A root `npm test` that only runs one workspace's test script is
    followed into that workspace, so its own runner (and coverage paths relative to it) are used."""
    scripts = _scripts(repo_dir / "package.json")
    prefix = ""
    if test_cmd == "npm test" and (m := _WORKSPACE.match(scripts.get("test", ""))):
        prefix = m[1].rstrip("/") + "/"
        test_cmd = f"npm test -w {m[1]}"
        scripts = _scripts(repo_dir / prefix / "package.json")
    lock = "".join(
        (repo_dir / n).read_text(encoding="utf-8", errors="replace")
        for n in ("package-lock.json", "yarn.lock")
        if (repo_dir / n).is_file()
    )
    runner = coverage_cmd.detect("npm test" if prefix else test_cmd, scripts, lock)
    return runner, test_cmd, prefix


def run_case(
    case_id: str,
    patches: list[Patch],
    real: dict[str, RealCase],
    *,
    work: Path,
    notes_dir: Path,
    emit: Callable[[dict[str, object]], None],
) -> None:
    """Install once for the case, then check every patch; `emit` gets one result row per patch."""
    repo_dir = patches[0].repo_dir
    assert repo_dir is not None
    image, test_cmd, work_bytes = _image_and_cmd(case_id, real)
    runner, test_cmd, prefix = _runner(repo_dir, test_cmd)
    run_id = f"sig-{case_id[:20]}-{secrets.token_hex(3)}"
    tree = CanonicalTree.from_dir(repo_dir)
    try:
        installed = checks.install_run(tree, run_id=run_id, image=image, snapshot_dir=work / run_id)
        if not installed.passed:
            for p in patches:
                emit({"key": key(p), "error": f"install failed: {installed.output_tail[-300:]}"})
            return
        if tree.deps_snapshot is not None and patches[0].package:
            release_notes.extract_from_snapshot(tree.deps_snapshot, patches[0].package, notes_dir / f"{case_id}.txt")
        for n, p in enumerate(patches, 1):
            files = source_changes(p.base, p.patched)
            row: dict[str, object] = {"key": key(p), "runner": runner.name, "changed": files}
            if files:
                t = _tree(repo_dir, p.patched)
                t.deps_snapshot = tree.deps_snapshot
                command = coverage_cmd.script(test_cmd, runner, files, prefix=prefix)
                done = checks.run_check(
                    t, run_id=run_id, check_no=n, image=image, command=command,
                    output_limit=OUTPUT_LIMIT, work_bytes=work_bytes,
                )  # fmt: skip
                probe, rc = coverage_cmd.parse(done.output_tail)
                row |= {"probe": probe, "visible_rc": rc, "timed_out": done.timed_out}
                if probe is None:
                    row["error"] = "no probe output"
                    row["tail"] = done.output_tail[-600:]
            emit(row)
    finally:
        checks.cleanup(run_id)
        shutil.rmtree(work / run_id, ignore_errors=True)
