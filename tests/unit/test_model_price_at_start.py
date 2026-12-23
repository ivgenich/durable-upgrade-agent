"""ddra-serve and ddra-live refuse a model with no price before any work (pricing/start_check.py)."""

import os
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from ddra.app import main
from ddra.console.errors import MAX_CHARS, explain
from ddra.core.config import MissingSettingsError, Settings
from ddra.live import run_pr
from ddra.pricing import load_prices, require_priced, start_check
from ddra.pricing.start_check import ModelNotPricedError

UNPRICED = "claude-sonnet-9"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("DDRA_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("DDRA_ENV_FILES", "none")


def _settings(tmp_path: Path, **extra: Any) -> Settings:
    pem = tmp_path / "app.pem"
    pem.write_text("not a key")
    values: dict[str, Any] = {
        "github_app_id": 1,
        "github_app_slug": "ddra-app",
        "github_private_key_path": pem,
        "anthropic_api_key": SecretStr("sk-test-not-a-real-key"),
        "webhook_secret": SecretStr("whsec"),
        "database_url": "postgresql://unused",
        "work_dir": tmp_path,
        "repos": "acme/widget",
        "budget_usd_per_day": 5.0,
    }
    return Settings(_env_file=None, **(values | extra))  # type: ignore[call-arg]


def test_the_message_names_the_model_the_priced_ones_and_what_to_do() -> None:
    with pytest.raises(ModelNotPricedError) as err:
        start_check.check(UNPRICED)
    said = str(err.value)
    assert f"the model {UNPRICED} has no price" in said
    assert all(model in said for model in load_prices().models)
    assert "Set DDRA_MODEL to one of them" in said
    assert explain(err.value) == said  # one plain line, not a traceback
    assert len(said) < MAX_CHARS  # not cut


@pytest.mark.parametrize("model", sorted(load_prices().models))
def test_a_priced_model_passes(model: str) -> None:
    start_check.check(model)


def test_the_default_model_has_a_price() -> None:
    start_check.check(Settings(_env_file=None).model)  # type: ignore[call-arg]


def test_the_service_does_not_start_with_an_unpriced_model(tmp_path: Path) -> None:
    with pytest.raises(ModelNotPricedError, match=UNPRICED):
        main.create_app(_settings(tmp_path, model=UNPRICED))


def test_a_missing_setting_is_named_before_the_model(tmp_path: Path) -> None:
    with pytest.raises(MissingSettingsError):
        main.create_app(_settings(tmp_path, model=UNPRICED, budget_usd_per_day=None))


def test_an_injected_engine_takes_any_model(tmp_path: Path) -> None:
    main.create_app(_settings(tmp_path, model="mock"), engine=object())  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("argv", "env", "setting"),
    [
        (["o/r", "1"], UNPRICED, "DDRA_MODEL"),
        (["o/r", "1", "--model", UNPRICED], "claude-sonnet-5-5", "--model"),
    ],
)
def test_ddra_live_refuses_before_it_reads_the_repo_list_or_github(
    argv: list[str], env: str, setting: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DDRA_MODEL", env)
    monkeypatch.setattr(run_pr, "live_runtime", lambda *_a, **_k: pytest.fail("went on"))
    with pytest.raises(SystemExit) as left:
        run_pr.main(argv)
    assert left.value.code == 1
    assert f"Set {setting} to one of them" in capsys.readouterr().err


def test_the_benchmark_keeps_its_own_refusal() -> None:
    with pytest.raises(SystemExit, match=f"no price for {UNPRICED}"):
        require_priced(load_prices(), UNPRICED)
