"""Compose: the service container has memory and process limits, and the long-running containers' logs rotate.
`docker compose config` reads the file as Docker does; it needs the CLI, not a daemon."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

COMPOSE = Path(__file__).resolve().parents[2] / "deploy" / "compose" / "compose.yaml"
LONG_RUNNING = ("ddra-local", "ddra-remote", "postgres")
GIB = 1024**3


def _compose_ok() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "compose", "version"], capture_output=True, check=False).returncode == 0


pytestmark = pytest.mark.skipif(not _compose_ok(), reason="no docker compose")


def _services(tmp_path: Path, **env: str) -> dict[str, dict[str, Any]]:
    for name in ("ddra.env", "alert.env"):
        (tmp_path / name).touch()
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("DDRA_", "DOCKER_SOCKET"))}
    proc = subprocess.run(
        ["docker", "compose", "-f", str(COMPOSE), "--profile", "*", "config", "--format", "json"],
        env=keep | {"DDRA_ETC": str(tmp_path)} | env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    services: dict[str, dict[str, Any]] = json.loads(proc.stdout)["services"]
    return services


def test_the_limits_and_the_log_rotation(tmp_path: Path) -> None:
    services = _services(tmp_path)
    for name in ("ddra-local", "ddra-remote"):
        assert int(services[name]["mem_limit"]) == 8 * GIB
        assert services[name]["pids_limit"] == 1024
    assert "mem_limit" not in services["postgres"]
    for name in LONG_RUNNING:
        assert services[name]["logging"] == {"driver": "json-file", "options": {"max-size": "20m", "max-file": "5"}}
    restarted = {n for n, s in services.items() if s.get("restart", "no") != "no"}
    assert restarted == set(LONG_RUNNING)  # a new long-running service needs the same


def test_an_operator_can_raise_them_and_empty_means_the_default(tmp_path: Path) -> None:
    raised = _services(tmp_path, DDRA_SERVICE_MEMORY="12g", DDRA_SERVICE_PIDS="2048")["ddra-remote"]
    assert (int(raised["mem_limit"]), raised["pids_limit"]) == (12 * GIB, 2048)
    empty = _services(tmp_path, DDRA_SERVICE_MEMORY="", DDRA_SERVICE_PIDS="")["ddra-remote"]
    assert (int(empty["mem_limit"]), empty["pids_limit"]) == (8 * GIB, 1024)
