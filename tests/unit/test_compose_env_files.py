"""Compose: no container of the service image reads an env file. HOME and the work folder are on a volume the
service's user can write, so a .env there would change settings at the next restart (core/config.py)."""

import re
from pathlib import Path

COMPOSE = (Path(__file__).resolve().parents[2] / "deploy" / "compose" / "compose.yaml").read_text()
OFF = "DDRA_ENV_FILES: none"


def _block(start: re.Pattern[str]) -> str:
    """The lines from `start` to the next line indented as far as it or less."""
    lines = COMPOSE.splitlines()
    at = next(i for i, line in enumerate(lines) if start.search(line))
    indent = len(lines[at]) - len(lines[at].lstrip())
    body = [lines[at]]
    for line in lines[at + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        body.append(line)
    return "\n".join(body)


def test_the_shared_environments_turn_env_files_off() -> None:
    assert OFF in _block(re.compile(r"^x-env: &env$"))
    assert OFF in _block(re.compile(r"environment: &alert-env$"))


def test_every_container_of_the_service_image_turns_env_files_off() -> None:
    """ddra-local and ddra-remote take x-env, alert-remote takes alert-local's environment, admin sets it itself."""
    for name, how in [
        ("ddra-local", "<<: *env"),
        ("ddra-remote", "<<: *env"),
        ("alert-local", "&alert-env"),
        ("alert-remote", "<<: *alert-env"),
        ("admin", OFF),
    ]:
        assert how in _block(re.compile(rf"^  {name}:")), name
