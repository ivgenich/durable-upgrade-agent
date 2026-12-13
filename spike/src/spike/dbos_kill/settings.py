"""Constants and DBOS configuration for check A."""

import os

from dbos import DBOSConfig

from spike.common.paths import OUT_DIR

LEDGER = OUT_DIR / "dbos_ledger.jsonl"
RECV_TIMEOUT_S = 20.0
KILL_DURING_RECV_AFTER_S = 5.0
KILL_ENV = "SPIKE_KILL_AT"
KILL_POINTS = ("between_one_and_two", "inside_step_two", "during_recv")
DATABASE_URL = os.environ.get(
    "SPIKE_DATABASE_URL", "postgresql://postgres:spike@127.0.0.1:55432/ddra_spike_sys"
)


def dbos_config() -> DBOSConfig:
    return {
        "name": "ddra-spike",
        "system_database_url": DATABASE_URL,
        "application_version": "spike-1",
        "log_level": "WARNING",
    }
