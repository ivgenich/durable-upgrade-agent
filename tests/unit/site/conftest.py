import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
# What the page reads or links to. The injection model run folders and the case repos are not read, so they are left
# out to keep this fast; the injection cases' patch files are read (distinct clean patches).
_COPY = [
    "results",
    "benchmarks/injection",
    "benchmarks/real/manifest.json",
    "benchmarks/holdout/manifest.json",
    "benchmarks/holdout-2/manifest.json",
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
            shutil.copytree(src, dest, ignore=shutil.ignore_patterns("injection-*", "repo", "hidden"))
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
    return root
