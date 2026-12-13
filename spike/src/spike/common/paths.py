"""Filesystem locations used by the spike."""

from pathlib import Path

SPIKE_ROOT = Path(__file__).resolve().parents[3]
PROJECT_ROOT = SPIKE_ROOT.parent
OUT_DIR = SPIKE_ROOT / "out"
CACHE_DIR = PROJECT_ROOT / ".cache"
DEPBENCH_TASKS = CACHE_DIR / "depbench" / "dataset" / "dataset" / "tasks"
WORK_DIR = CACHE_DIR / "work"
