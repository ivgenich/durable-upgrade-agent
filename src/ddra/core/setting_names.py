"""Refuse a `DDRA_*` setting whose name ddra does not know, at the start of the service.

An unknown name used to be ignored, so a misspelled `DDRA_REQUIRE_SANDBOX_RUNTIME` left the weaker sandbox in place
without a word. Now `ddra-serve` and `ddra-live` stop and name it, with the closest known name. Only the name is ever
shown, never the value. A blank value counts as unset, as everywhere in the settings, and is not reported.

Looked at: the process environment, and the env files the settings are read from. NOT_SETTINGS lists the names other
parts of ddra read; a test (tests/unit/test_setting_names.py) keeps it complete.
"""

import difflib
import os
from collections.abc import Iterable, Mapping
from pathlib import Path

from dotenv import dotenv_values

from ddra.core import secret_files
from ddra.core.config import Settings, env_files
from ddra.core.settings_error import env_name

PREFIX = "DDRA_"
# Known names that are no field of Settings. They may stand in the service's environment: a Linux host keeps one set of
# files under /etc/ddra for several commands, and a developer's shell holds what the tests and scripts read.
NOT_SETTINGS = frozenset(
    {
        "DDRA_ENV_FILES",  # core/config.py
        "DDRA_ANTHROPIC_API_KEY",  # the other name of ANTHROPIC_API_KEY
        # ddra-alert, ddra-offhost, the backup jobs
        "DDRA_ALERT_COMMAND",
        "DDRA_ALERT_DISK_PATHS",
        "DDRA_ALERT_HEARTBEAT_URL",
        "DDRA_ALERT_STATE",
        "DDRA_ALERT_TITLE",
        "DDRA_ALERT_WEBHOOK_URL",
        "DDRA_BACKUP_ARGS",
        "DDRA_BACKUP_DIR",
        "DDRA_BACKUP_MAX_AGE_H",
        "DDRA_HEALTHZ_URL",
        # compose.env: read by docker compose, not by the service
        "DDRA_ATTEST_KEY_FILE",
        "DDRA_BACKUP_COPY_KEY",
        "DDRA_BACKUP_S3_SECRET",
        "DDRA_ETC",
        "DDRA_IMAGE",
        "DDRA_PORT",
        "DDRA_PROFILE",
        "DDRA_REPO_SETTINGS_FILE",
        "DDRA_SANDBOX_DOCKER_HOST",
        "DDRA_SERVICE_MEMORY",
        "DDRA_SERVICE_PIDS",
        # other commands
        "DDRA_OTLP_ENDPOINT",
        "DDRA_OTLP_HEADERS",
        "DDRA_WEBHOOK_URL",
        "DDRA_DEPBENCH_DIR",
        "DDRA_SHADOW_ANTHROPIC_API_KEY",
        "DDRA_SHADOW_CASE_USD",
        "DDRA_SHADOW_NIGHT_USD",
        "DDRA_SHADOW_PAID",
        # tests and scripts
        "DDRA_FAILPOINT",
        "DDRA_DATABASE_URL_BASE",
        "DDRA_KILL_REPEATS",
        "DDRA_KILL_WRITES_LOG",
        "DDRA_NPM_REPORTER_CACHE",
        "DDRA_PRICED_CALL_LOG",
        "DDRA_REAL_CASES",
        "DDRA_REQUIRE_DOCKER",
        "DDRA_REQUIRE_NPM_REPORTERS",
        "DDRA_WORKER_DATABASE_URL",
    }
)
OTHER_PREFIXES = ("DDRA_TEST_", "DDRA_E2E_", "DDRA_LOAD_")  # tests and scripts too


class UnknownSettingError(RuntimeError):
    """The message names the setting and where it was found, never its value."""


def known() -> frozenset[str]:
    fields = {env_name(field) for field in Settings.model_fields}
    return frozenset(fields | NOT_SETTINGS | {f"{name}_FILE" for name in secret_files.NAMES})


def unknown(names: Iterable[str]) -> list[str]:
    """The DDRA_ names nobody reads. Case does not count, as in pydantic-settings."""
    have = known()
    ours = {n for n in names if n.upper().startswith(PREFIX)}
    return sorted(n for n in ours if n.upper() not in have and not n.upper().startswith(OTHER_PREFIXES))


def _set(values: Mapping[str, str | None]) -> list[str]:
    return [name for name, value in values.items() if (value or "").strip()]


def check(environ: Mapping[str, str] | None = None) -> None:
    """Raise UnknownSettingError for every unknown name at once."""
    environ = os.environ if environ is None else environ
    said = [_line(name, "the environment") for name in unknown(_set(environ))]
    for file in env_files(environ):
        path = Path(file).expanduser()
        if path.is_file():
            # interpolate=False: a `${NAME}` in a value is not looked up; only the names matter here
            said += [_line(name, str(file)) for name in unknown(_set(dotenv_values(path, interpolate=False)))]
    mode = environ.get("DDRA_ENV_FILES", "").strip()
    if mode and mode != "none":
        said.append("DDRA_ENV_FILES can only be none, or left out")
    if said:
        what_now = ". Correct the name or remove the line (docs/OPERATIONS.md, Settings)"
        raise UnknownSettingError("; ".join(said) + what_now)


def _line(name: str, where: str) -> str:
    close = difflib.get_close_matches(name.upper(), sorted(known()), n=1, cutoff=0.8)
    hint = f" (did you mean {close[0]}?)" if close else ""
    return f"unknown setting {name} in {where}{hint}"
