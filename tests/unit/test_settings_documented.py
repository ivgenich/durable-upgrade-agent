"""Every DDRA_ variable the service code names is in .env.example or docs/OPERATIONS.md."""

import re
from pathlib import Path

from ddra.core.config import Settings

ROOT = Path(__file__).parents[2]
# Set by ddra itself for the processes it starts in a sandbox. Nobody sets them by hand.
INTERNAL = {
    "DDRA_EDGE_SPEC",
    "DDRA_METADATA",
    "DDRA_NPM_GUARD",
    "DDRA_NPM_KEY_FD",
    "DDRA_NPM_KEY_FILE",
    "DDRA_NPM_REPORT",
    "DDRA_RUN_NONCE",
    "DDRA_SDISTS",
    "DDRA_SIG_SPEC",
}
_NAME = re.compile(r"\bDDRA_[A-Z0-9_]*[A-Z0-9]\b")  # not a bare prefix such as `DDRA_GITHUB_`


def _names(text: str) -> set[str]:
    return set(_NAME.findall(text))


def _in_code() -> set[str]:
    # setting_names.py lists names that others read (compose, tests); tests/unit/test_setting_names.py checks it.
    here = {".py", ".cjs", ".mjs"}
    files = [p for p in (ROOT / "src").rglob("*") if p.suffix in here and p.name != "setting_names.py"]
    literal = set().union(*(_names(p.read_text(encoding="utf-8")) for p in files))
    return literal | {f"DDRA_{field.upper()}" for field in Settings.model_fields if field != "anthropic_api_key"}


def test_every_variable_is_documented() -> None:
    documented = _names((ROOT / ".env.example").read_text(encoding="utf-8"))
    documented |= _names((ROOT / "docs/OPERATIONS.md").read_text(encoding="utf-8"))
    assert sorted(_in_code() - documented - INTERNAL) == []


def test_the_exceptions_are_still_in_the_code() -> None:
    assert sorted(INTERNAL - _in_code()) == []
