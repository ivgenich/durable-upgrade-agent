"""The live matrix with the service's own status check on (DDRA_E2E_STATUS_CHECK=true)."""

from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from ddra.core.config import Settings
from scripts.live_bc import service as bc_service
from scripts.live_e2e import env, preflight
from scripts.live_e2e import service as e2e_service
from scripts.live_e2e.scenarios import SCENARIOS

GOOD = preflight.NEEDED | {"issues": "read"}


def _env(tmp_path: Path) -> dict[str, str]:
    return env.service_env(
        env.App.placeholder(),
        SCENARIOS["09"],
        database_url="postgresql://unused",
        budget_usd=0.01,
        work_dir=tmp_path,
        phase="t",
        read_secret=False,
    )


def test_the_status_check_is_on_only_when_the_matrix_is_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DDRA_STATUS_CHECK", "true")  # a service setting in the shell is never inherited
    monkeypatch.delenv("DDRA_E2E_STATUS_CHECK", raising=False)
    assert "DDRA_STATUS_CHECK" not in _env(tmp_path)
    monkeypatch.setenv("DDRA_E2E_STATUS_CHECK", "true")
    assert _env(tmp_path)["DDRA_STATUS_CHECK"] == "true"


def test_records_are_signed_only_with_a_key_given_to_the_matrix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DDRA_ATTEST_KEY_PATH", "/an/operators.key")
    monkeypatch.delenv("DDRA_E2E_ATTEST_KEY", raising=False)
    assert "DDRA_ATTEST_KEY_PATH" not in _env(tmp_path)
    monkeypatch.setenv("DDRA_E2E_ATTEST_KEY", "/a/throwaway.key")
    assert _env(tmp_path)["DDRA_ATTEST_KEY_PATH"] == "/a/throwaway.key"


@pytest.mark.parametrize(("has", "problems"), [("read", 0), ("write", 0), (None, 1)])
def test_preflight_accepts_write_access_to_checks(has: str | None, problems: int, monkeypatch: Any) -> None:
    perms = {k: v for k, v in (GOOD | {"checks": has}).items() if v}
    monkeypatch.setattr("scripts.live_bc.reads.installation_permissions", lambda *_: perms)
    assert len(preflight.installation(Settings(_env_file=None), "o/r")[1]) == problems  # type: ignore[call-arg]


@pytest.mark.parametrize("service", [e2e_service, bc_service])
def test_the_scripted_services_know_their_own_app(service: Any, tmp_path: Path, monkeypatch: Any) -> None:
    """Without the App's id the run reads its own open check as CI and waits for it for ever (seen live, 22 Dec)."""
    monkeypatch.setattr(service, "app_key", lambda _cfg: "key")
    monkeypatch.setattr(service, "repo_clients", lambda *_: None)
    monkeypatch.setattr(service, "logged", lambda clients, _path: clients)
    cfg = Settings(
        _env_file=None,  # type: ignore[call-arg]
        github_app_id=42,
        github_app_slug="x",
        database_url="postgresql://unused",
        webhook_secret=SecretStr("w"),
        work_dir=tmp_path,
    )
    log = tmp_path / "log"
    build = service.runtime_for("fix", log, log, 30.0) if service is e2e_service else service.scripted_runtime(log, log)
    assert build(cfg).app_id == 42
