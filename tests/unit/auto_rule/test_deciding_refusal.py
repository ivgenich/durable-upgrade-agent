"""pristine_steps.deciding_run refuses, with no test run, a patch that edits a plugin module the head names."""

import base64
from pathlib import Path
from typing import Any

import pytest

from ddra.verification import auto_rule
from ddra.workflows import pristine_steps, verify_steps


def _no_run(*a: Any) -> dict[str, Any]:
    raise AssertionError("no test run expected")


@pytest.mark.parametrize(
    ("conftest", "why"),
    [
        ("pytest_plugins = ['helpers.plug']\n", auto_rule.PATCH_EDITS_PLUGIN),
        ("pytest_plugins = PLUGINS\n", auto_rule.PLUGINS_UNRESOLVED),
    ],
)
def test_a_patched_or_unreadable_plugin_list_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, conftest: str, why: str
) -> None:
    (tmp_path / "conftest.py").write_text(conftest)
    monkeypatch.setattr(verify_steps, "verify_check", _no_run)
    patch = {"src/helpers/plug.py": base64.b64encode(b"x = 1\n").decode()}
    result = pristine_steps.deciding_run("r", str(tmp_path), patch, "python -m pytest -q", "uv", [])
    assert result == {"refused": why, "dropped": []}
    assert auto_rule.judge({}, {}, result) == why
