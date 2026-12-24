"""ddra-live reads `<NAME>_FILE` secrets, as ddra-serve does: the compose stack sets nothing else."""

from pathlib import Path

import pytest

from ddra.core.config import Settings
from ddra.live import run_pr


class _StopError(Exception):
    pass


def test_live_reads_the_database_url_and_the_key_from_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name, value in (("DDRA_DATABASE_URL", "postgresql://u:p@h/d"), ("ANTHROPIC_API_KEY", "a-key")):
        (tmp_path / name).write_text(value + "\n")
        monkeypatch.setenv(name, "")  # so that what load() writes is undone after the test
        monkeypatch.setenv(f"{name}_FILE", str(tmp_path / name))
    monkeypatch.setenv("DDRA_ENV_FILES", "none")
    seen: list[Settings] = []

    def live_runtime(settings: Settings, **_kwargs: object) -> None:
        seen.append(settings)
        raise _StopError

    monkeypatch.setattr(run_pr, "live_runtime", live_runtime)
    with pytest.raises(_StopError):
        run_pr._prepare(["acme/widget", "1"])
    assert seen[0].database_url == "postgresql://u:p@h/d"
    assert seen[0].anthropic_api_key is not None
    assert seen[0].anthropic_api_key.get_secret_value() == "a-key"
