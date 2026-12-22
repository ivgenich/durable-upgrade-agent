"""Which source builds a case's install may do: the service's own preflight answer (security.python_checks)."""

import shutil
from pathlib import Path

from ddra.bench.case_load import Case
from ddra.ecosystems import dispatch
from ddra.ecosystems.python.layout import Layout
from ddra.security import python_checks


def allowed(case: Case, scratch: Path) -> list[list[object]]:
    """A case with a `base/` folder (the files the bump changed, as they were before it) gets the service's own
    preflight answer for which sdists may be built: base = repo/ with base/ laid over it."""
    if not (case.root / "base").is_dir() or not isinstance(layout := dispatch.classify_dir(case.repo_dir), Layout):
        return []
    base = scratch / "preflight-base"
    shutil.copytree(case.repo_dir, base, symlinks=True, dirs_exist_ok=True)
    shutil.copytree(case.root / "base", base, dirs_exist_ok=True)
    return python_checks.allowed_sdists(base, case.repo_dir, layout)
