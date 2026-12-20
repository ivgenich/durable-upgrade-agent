"""`ddra-alert`: the Mac alert agent's checks, plus /healthz, for a Linux host or the compose stack.

  check   send each alert that is due: a stuck run, spend over 80% of the daily cap, the service down (no
          heartbeat), the database not reachable or refusing our settings, /healthz not answering 200
          and, when set: a sandbox TLS certificate near expiry, no recent backup, a missing or stale off-host
          backup copy, a disk nearly full (alert/host_checks.py); then the dead-man ping
          (DDRA_ALERT_HEARTBEAT_URL, alert/deadman.py). "No off-host copy configured" is printed, not sent.
  test    send one test alert at once (no repeat limit), to check the channel

The checks are the Mac's (ddra/mac/alerts.py) and so is the repeat limit: the same alert at most every 6 hours,
recorded in a small JSON file (DDRA_ALERT_STATE). The channel is DDRA_ALERT_COMMAND and/or DDRA_ALERT_WEBHOOK_URL
(alert/channel.py). Exit 1 when a channel failed or none is set, so the systemd unit shows as failed.
Settings (database URL, daily cap) come from the same places as ddra-serve's.
"""

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TextIO

import psycopg

from ddra.alert import deadman, healthz, host_checks
from ddra.alert.channel import Channel
from ddra.core import secret_files
from ddra.core.config import Settings
from ddra.mac import alerts, report
from ddra.mac.alerts import Alert
from ddra.storage.db import connect
from ddra.storage.db_errors import is_connection_loss

DEFAULT_STATE = Path("/var/lib/ddra/alerts-sent.json")
TEST_TEXT = "ddra: test alert from ddra-alert test"
RESTART = "restart ddra-serve (systemctl restart ddra-serve, or compose up with its profile)"


def database_alerts(settings: Settings) -> list[Alert]:
    """The Mac checks over the last 24 hours, or the one alert that says why the database cannot be read."""
    try:
        with connect(settings.database_url, connect_timeout=10) as conn:
            summary = report.gather(conn, daily_cap_usd=settings.budget_usd_per_day)
    except psycopg.Error as exc:
        return [alerts.database_down(type(exc).__name__, lost=is_connection_loss(exc), restart=RESTART)]
    return alerts.check(summary)


def gather(
    settings: Settings, env: Mapping[str, str], health: Callable[[str], Alert | None] = healthz.check
) -> list[Alert]:
    found = database_alerts(settings)
    down = health(env.get("DDRA_HEALTHZ_URL", "").strip() or healthz.DEFAULT_URL)
    return [*found, *([down] if down else []), *host_checks.check(env)]


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    settings: Callable[[], Settings] = Settings,
    out: TextIO | None = None,
    collect: Callable[[Settings, Mapping[str, str]], list[Alert]] = gather,
    now: Callable[[], float] = time.time,
    ping: Callable[[str], bool] = deadman.ping,
) -> int:
    p = argparse.ArgumentParser(prog="ddra-alert", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("command", choices=("check", "test"))
    args = p.parse_args(argv)
    if env is None:
        secret_files.load()  # DDRA_DATABASE_URL_FILE (the compose stack)
        env = os.environ
    write = (out or sys.stdout).write
    channel = Channel.from_env(env)
    if not channel.configured:
        write("ddra-alert: no channel: set DDRA_ALERT_COMMAND or DDRA_ALERT_WEBHOOK_URL\n")
        return 1
    if args.command == "test":
        ok = channel.send(TEST_TEXT)
        write(f"{'sent' if ok else 'failed'} ({channel.describe()}): {TEST_TEXT}\n")
        return 0 if ok else 1
    state = Path(env.get("DDRA_ALERT_STATE", "").strip() or DEFAULT_STATE)
    for line in host_checks.warnings(env):
        write(f"warning: {line}\n")
    fresh = alerts.due(collect(settings(), env), state, now=now())
    failed = [a for a in fresh if not _send(channel, a, write)]
    unrecord(state, [a.key for a in failed])  # tried again at the next check, not 6 hours later
    if not fresh:
        write("ddra-alert: nothing due\n")
    pinged = True
    heartbeat = env.get("DDRA_ALERT_HEARTBEAT_URL", "").strip()
    if heartbeat and failed:  # the channel is broken: let the dead-man check fire instead of saying "all well"
        write("dead-man ping: skipped, an alert could not be sent\n")
    elif heartbeat:
        pinged = ping(heartbeat)
        write("dead-man ping: " + ("sent\n" if pinged else "FAILED\n"))
    return 1 if failed or not pinged else 0


def _send(channel: Channel, alert: Alert, write: Callable[[str], object]) -> bool:
    ok = channel.send(alert.text)
    write(f"{'alert' if ok else 'alert NOT sent'}: {alert.text}\n")
    return ok


def unrecord(log: Path, keys: list[str]) -> None:
    """Drop `keys` from the sent log that alerts.due just wrote."""
    if not keys:
        return
    sent = json.loads(log.read_text())
    log.write_text(json.dumps({k: t for k, t in sent.items() if k not in keys}, indent=1, sort_keys=True))
