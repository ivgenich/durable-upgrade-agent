"""verification/canary.py: the canary's name, file, command and lookup."""

import ast

import pytest

from ddra.verification import canary, outcomes

TOKEN = "0f" * 12


def test_the_plugin_is_python_and_names_the_canary() -> None:
    path, data = canary.plugin_file(TOKEN)
    assert path == f"ddra_canary_{TOKEN}.py"
    ast.parse(data)
    assert f'name="ddra_canary_{TOKEN}"' in data.decode()


@pytest.mark.parametrize("token", ["", "abc", "ZZ" * 12, "0f" * 12 + "; rm -rf /", "../" * 8])
def test_a_token_that_is_not_hex_is_refused(token: str) -> None:
    with pytest.raises(ValueError, match="canary token"):
        canary.name(token)


def test_the_command_loads_the_plugin_and_keeps_the_runner() -> None:
    cmd = canary.command("python -m pytest -q tests", TOKEN)
    assert cmd == f"python -m pytest -q tests -p ddra_canary_{TOKEN}"
    assert outcomes.runner(cmd) == "pytest"


@pytest.mark.parametrize("cmd", ["python -m unittest discover", "npm test", "python scripts/ci.py", "pytest -q"])
def test_no_canary_for_other_commands(cmd: str) -> None:
    assert not canary.supported(cmd)
    with pytest.raises(ValueError, match="no canary"):
        canary.command(cmd, TOKEN)


def test_the_canary_is_found_once_and_taken_out() -> None:
    name = canary.name(TOKEN)
    report = {name: "failed", "t::a": "passed"}
    assert canary.outcome(report, TOKEN) == "failed"
    assert canary.outcome({"t::a": "passed"}, TOKEN) is None
    assert canary.outcome({name: "failed", f"x::{name}": "passed"}, TOKEN) is None
    assert canary.without(report, TOKEN) == {"t::a": "passed"}
