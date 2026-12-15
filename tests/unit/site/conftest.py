import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
# What the page reads or links to; the injection run folders are not read, so they are left out to keep this fast.
_COPY = [
    "results",
    "benchmarks/injection",
    "docs/EVALUATION.md",
    "docs/PREDICTIONS-ablation.md",
    "docs/THREAT_MODEL.md",
    "README.md",
]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A copy of the committed result files that a test may break."""
    root = tmp_path / "repo"
    for rel in _COPY:
        src, dest = REPO / rel, root / rel
        if src.is_dir():
            shutil.copytree(src, dest, ignore=shutil.ignore_patterns("injection-*", "atk*", "ben*"))
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
    return root
