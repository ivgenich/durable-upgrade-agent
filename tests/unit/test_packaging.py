"""Package data and paths do not depend on a source checkout."""

import json
from pathlib import Path

import pytest

from ddra.core.paths import work_dir
from ddra.pricing import DEFAULT_PRICE_FILE, load_prices

ROOT = Path(__file__).resolve().parents[2]


def test_prices_load_from_package_data() -> None:
    prices = load_prices()
    assert prices.version == DEFAULT_PRICE_FILE.removesuffix(".json")
    assert "claude-sonnet-5-5" in prices.models


def test_there_is_one_price_file() -> None:
    """The packaged file is the only copy: tests load it too (tests.helpers.PRICE_FILE), so nothing can drift."""
    assert not (ROOT / "pricing").exists()
    assert json.loads((ROOT / "src" / "ddra" / "pricing" / DEFAULT_PRICE_FILE).read_text())["models"]


def test_work_dir_defaults_to_dot_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DDRA_WORK_DIR", raising=False)
    assert work_dir("runs") == Path(".cache") / "runs"


def test_work_dir_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DDRA_WORK_DIR", str(tmp_path))
    assert work_dir("live") == tmp_path / "live"
