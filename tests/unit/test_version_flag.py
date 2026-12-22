"""--version of every console script, from the installed package, also when the settings are broken."""

import tomllib
from importlib import import_module
from importlib.metadata import version
from pathlib import Path

import pytest

from ddra.core import version as ddra_version

ROOT = Path(__file__).parents[2]
SCRIPTS: dict[str, str] = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]


@pytest.mark.parametrize("script", sorted(SCRIPTS))
def test_every_script_prints_its_version(
    script: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DDRA_MAX_LLM_CALLS", "0")  # a setting no Settings() accepts
    monkeypatch.setattr("sys.argv", [script, "--version"])
    module, func = SCRIPTS[script].split(":")
    with pytest.raises(SystemExit) as exit_:
        getattr(import_module(module), func)()
    assert exit_.value.code == 0
    assert capsys.readouterr().out == f"{script} {version('durable-upgrade-agent')}\n"


def test_a_tree_that_is_not_installed_says_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ddra_version, "DISTRIBUTION", "no-such-distribution")
    assert ddra_version.installed() == "unknown"


def test_the_public_proxy_serves_only_the_webhook_path() -> None:
    """/metrics has the version, so it must not be public."""
    lines = (ROOT / "deploy" / "linux" / "caddy" / "Caddyfile").read_text().splitlines()
    handled = [line.strip() for line in lines if line.strip().startswith(("handle", "reverse_proxy", "respond"))]
    assert handled == ["handle /webhooks/github {", "reverse_proxy 127.0.0.1:8000", "handle {", "respond 404"]
