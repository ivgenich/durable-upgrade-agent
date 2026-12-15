"""V3-01: the spike reads its API key from the environment only, never from a file."""

import builtins
import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

FILE = Path(__file__).resolve().parents[2] / "spike" / "src" / "spike" / "repair" / "credentials.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("spike_credentials", FILE)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_missing_key_raises_without_touching_the_filesystem(monkeypatch: pytest.MonkeyPatch) -> None:
    creds = _load()
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    def no_files(*_a: object, **_k: object) -> None:
        raise AssertionError("the spike read a file for its key")

    monkeypatch.setattr(builtins, "open", no_files)
    monkeypatch.setattr(Path, "read_text", no_files)
    with pytest.raises(RuntimeError, match="set ANTHROPIC_API_KEY"):
        creds.anthropic_api_key()


def test_the_key_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-value")
    assert _load().anthropic_api_key() == "test-value"
