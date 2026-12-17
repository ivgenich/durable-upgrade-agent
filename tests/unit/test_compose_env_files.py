"""Compose: no container of the service image reads an env file. HOME and the work folder are on a volume the
service's user can write, so a .env there would change settings at the next restart (core/config.py).

Every service is found from the file itself: one that names the image, or merges (`<<: *x`) an anchor that does,
at any depth. Its environment, its own or merged in, must set DDRA_ENV_FILES=none."""

import re
from pathlib import Path

COMPOSE = (Path(__file__).resolve().parents[2] / "deploy" / "compose" / "compose.yaml").read_text()
LINES = COMPOSE.splitlines()
OFF = "DDRA_ENV_FILES: none"
IMAGE = "${DDRA_IMAGE:-ddra:local}"


def _block(at: int) -> list[str]:
    """Line `at` and the lines under it (indented further)."""
    indent = len(LINES[at]) - len(LINES[at].lstrip())
    body = [LINES[at]]
    for line in LINES[at + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        body.append(line)
    return body


def _anchor(name: str) -> list[str]:
    at = next(i for i, line in enumerate(LINES) if re.search(rf": &{re.escape(name)}(\s|$)", line))
    return _block(at)


def _merges(body: list[str], depth: int) -> list[str]:
    """The anchors merged at the block's own level (not inside its sub-blocks)."""
    pad = " " * depth
    return [m.group(1) for line in body if (m := re.match(rf"^{pad}<<: \*([\w-]+)", line))]


def _uses_image(body: list[str], depth: int) -> bool:
    if any(re.match(rf"^{' ' * depth}image: {re.escape(IMAGE)}$", line) for line in body):
        return True
    return any(_uses_image(_anchor(a), _indent(_anchor(a)[0]) + 2) for a in _merges(body, depth))


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _env_off(body: list[str], depth: int) -> bool:
    """The block's `environment:` (with what it merges), or else the environment of what the block merges."""
    pad = " " * depth
    at = next((i for i, line in enumerate(body) if re.match(rf"^{pad}environment:", line)), None)
    if at is None:
        return any(_env_off(_anchor(a), _indent(_anchor(a)[0]) + 2) for a in _merges(body, depth))
    env = _block(LINES.index(body[0]) + at)
    return OFF in "\n".join(env) or any(OFF in "\n".join(_anchor(a)) for a in _merges(env, depth + 2))


def _services() -> dict[str, list[str]]:
    at = LINES.index("services:")
    return {
        m.group(1): _block(at + 1 + i)
        for i, line in enumerate(_block(at)[1:])
        if (m := re.match(r"^  ([\w-]+):", line))
    }


def test_every_container_of_the_service_image_turns_env_files_off() -> None:
    ours = {name: body for name, body in _services().items() if _uses_image(body, 4)}
    assert {"ddra-local", "ddra-remote", "alert-local", "alert-remote", "admin"} <= set(ours)
    assert "postgres" not in ours
    assert "backup" not in ours
    for name, body in ours.items():
        assert _env_off(body, 4), name
