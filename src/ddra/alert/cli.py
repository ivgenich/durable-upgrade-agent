"""`ddra-alert`: the Mac alert agent's checks, plus /healthz, for a Linux host or the compose stack.

  check   send each alert that is due: a stuck run, a model API that refuses the key or the account, the last
          runs all failed (mac/failed_runs.py), spend over 80% of the daily cap, the service down (no heartbeat),
          the database not reachable or refusing our settings, /healthz not answering 200,
          the service without contact to GitHub for DDRA_ALERT_GITHUB_H hours (alert/github_contact.py)
          and, when set: a sandbox TLS certificate near expiry, no recent backup, a missing or stale off-host
          backup copy, a disk nearly full (alert/host_checks.py); then the dead-man ping
          (DDRA_ALERT_HEARTBEAT_URL, alert/deadman.py). "No off-host copy configured" is printed, not sent.
  test    send one test alert at once (no repeat limit), to check the channel

The checks are the Mac's (ddra/mac/alerts.py) and so is the repeat limit: the same alert at most every 6 hours,
recorded in a small JSON file (DDRA_ALERT_STATE), per channel: with both a command and a webhook set, a failed one
is tried again at the next pass and the one that worked is not repeated. The channel is DDRA_ALERT_COMMAND and/or
DDRA_ALERT_WEBHOOK_URL (alert/channel.py). Exit 1 when a channel failed or none is set, so the systemd unit shows as
failed. An alert is recorded only once its send worked, so a pass stopped half-way (systemd's TimeoutStartSec, a
SIGTERM) leaves the unsent ones for the next pass. A pass stops sending after PASS_BUDGET_S (90 s, under the unit's
120 s); what is left goes out at the next pass. A channel that cannot be used stops the pass before anything is
sent: one line, exit 1; so does a DDRA_ALERT_HEARTBEAT_URL that is not an http(s) URL. A bad DDRA_HEALTHZ_URL does
not stop the pass: it is a failed /healthz check, one alert sent with the others. Settings that do not validate:
one line, exit 1, and one alert that says so (same limit). A state file that is not valid JSON is read as empty (a
warning line). One that cannot be written does not stop the pass: every due alert is sent, then one that says so,
the dead-man ping is skipped, and the exit is 1 (repeats are better than silence). The database read is bounded
(mac/db_read.py): a database that does not answer in time is an alert, inside PASS_BUDGET_S.
Settings (database URL, daily cap) come from the same places as ddra-serve's.
"""

import argparse
import os
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TextIO

from pydantic import ValidationError

from ddra.alert import deadman, healthz, host_checks
from ddra.alert.channel import SEND_S, Channel, url_ok
from ddra.core import secret_files, settings_error, version
from ddra.core.config import Settings
from ddra.mac import alerts, db_read
from ddra.mac.alerts import Alert

DEFAULT_STATE = Path("/var/lib/ddra/alerts-sent.json")
TEST_TEXT = "ddra: test alert from ddra-alert test"
PASS_BUDGET_S = 90.0  # ddra-alert.service stops a pass at 120 s; the sends stop here, with time to spare
STATE_FAILED = "state|write"  # in _deliver's result: the state file could not be written
RESTART = "restart ddra-serve (systemctl restart ddra-serve, or compose up with its profile)"


def database_alerts(settings: Settings) -> list[Alert]:
    """The Mac checks over the last 24 hours, or the one alert that says why the database cannot be read. Bounded by
    db_read.LIMIT_S: a hung database is an alert, inside PASS_BUDGET_S."""
    summary, down = db_read.summary_or_alert(
        lambda: db_read.summary(settings.database_url, settings.budget_usd_per_day), restart=RESTART
    )
    if down is not None:
        return [down]
    assert summary is not None
    return alerts.check(summary, waiting_after_s=settings.alert_waiting_h * 3600)


def gather(
    settings: Settings, env: Mapping[str, str], health: Callable[[str, float], list[Alert]] = healthz.alerts
) -> list[Alert]:
    found = database_alerts(settings)
    url = env.get("DDRA_HEALTHZ_URL", "").strip() or healthz.DEFAULT_URL
    return [*found, *health(url, settings.alert_github_h), *host_checks.check(env)]


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    settings: Callable[[], Settings] = Settings,
    out: TextIO | None = None,
    collect: Callable[[Settings, Mapping[str, str]], list[Alert]] = gather,
    now: Callable[[], float] = time.time,
    ping: Callable[[str], bool] = deadman.ping,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    started = clock()
    p = argparse.ArgumentParser(prog="ddra-alert", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    version.add_flag(p)
    p.add_argument("command", choices=("check", "test"))
    args = p.parse_args(argv)
    write = (out or sys.stdout).write
    if env is None:
        try:
            secret_files.load()  # DDRA_DATABASE_URL_FILE (the compose stack)
        except secret_files.SecretFileError as exc:
            write(f"ddra-alert: {exc}\n")
            return 1
        env = os.environ
    channel = Channel.from_env(env)
    if not channel.configured:
        write("ddra-alert: no channel: set DDRA_ALERT_COMMAND or DDRA_ALERT_WEBHOOK_URL\n")
        return 1
    heartbeat = env.get("DDRA_ALERT_HEARTBEAT_URL", "").strip()
    # Not DDRA_HEALTHZ_URL: a bad one is a failed /healthz check (healthz.py), sent with the other alerts.
    problem = channel.problem() or _bad_url(env, "DDRA_ALERT_HEARTBEAT_URL")
    if problem:  # before alerts.due: a pass that cannot send must not record anything as sent
        write(f"ddra-alert: {problem}\n")
        return 1
    if args.command == "test":
        ok = channel.send(TEST_TEXT)
        write(f"{'sent' if ok else 'failed'} ({channel.describe()}): {TEST_TEXT}\n")
        return 0 if ok else 1
    state = Path(env.get("DDRA_ALERT_STATE", "").strip() or DEFAULT_STATE)
    try:
        cfg = settings()
    except ValidationError as exc:
        why = f"bad setting: {settings_error.line(exc)}"
        write(f"ddra-alert: {why}\n")
        bad = Alert("settings:invalid", f"ddra: ddra-alert cannot run its checks, {why}")
        _deliver(channel, [bad], state, now(), write, lambda: clock() - started)
        return 1
    for line in [*host_checks.warnings(env), *host_checks.setting_warnings(env)]:
        write(f"warning: {line}\n")
    found = collect(cfg, env)
    failed = _deliver(channel, found, state, now(), write, lambda: clock() - started)
    pinged = True
    if heartbeat and failed:  # the channel is broken: let the dead-man check fire instead of saying "all well"
        write("dead-man ping: skipped, an alert could not be sent or recorded\n")
    elif heartbeat:
        pinged = ping(heartbeat)
        write("dead-man ping: " + ("sent\n" if pinged else "FAILED\n"))
    return 1 if failed or not pinged else 0


def _bad_url(env: Mapping[str, str], name: str) -> str | None:
    found = env.get(name, "").strip()
    return f"bad {name}: not an http(s) URL with a host" if found and not url_ok(found) else None


def _deliver(
    channel: Channel,
    found: list[Alert],
    state: Path,
    at: float,
    write: Callable[[str], object],
    elapsed: Callable[[], float],
) -> list[str]:
    """Send each alert that is due, through each channel it is due on, and record each send once it worked. One
    entry per alert and channel (`<alert key>|<channel>`), so a channel that failed is retried alone. Returns the
    entries not sent: failed, or left for the next pass when the time budget ran out. A state file that cannot be
    written does not stop the pass: every due alert is still sent, then one more says so, and STATE_FAILED is
    returned with the rest (exit 1)."""
    if (problem := alerts.state_problem(state)) is not None:
        write(f"warning: {problem}\n")
    failed, unwritable = _send_due(channel, found, state, at, write, elapsed)
    if unwritable is None:
        return failed
    write(f"ddra-alert: alert state cannot be written ({unwritable}) at {state}: alerts repeat at every pass\n")
    if elapsed() + SEND_S <= PASS_BUDGET_S:
        bad = alerts.state_unwritable(state, unwritable)
        failed += [f"{bad.key}|{n}" for n in _send(channel, bad, list(channel.names), write)]
    return [*failed, STATE_FAILED]


def _send_due(
    channel: Channel,
    found: list[Alert],
    state: Path,
    at: float,
    write: Callable[[str], object],
    elapsed: Callable[[], float],
) -> tuple[list[str], str | None]:
    """The entries not sent, and why the state file could not be written (None: it could, or nothing to write)."""
    due = {d.key for d in alerts.pending([Alert(f"{a.key}|{n}", a.text) for a in found for n in channel.names],
                                         state, now=at)}  # fmt: skip
    if not due:
        write("ddra-alert: nothing due\n")
        return [], None
    failed: list[str] = []
    unwritable: str | None = None
    for a in found:
        names = [n for n in channel.names if f"{a.key}|{n}" in due]
        if not names:
            continue
        if elapsed() + SEND_S > PASS_BUDGET_S:
            write(f"alert left for the next pass (time budget): {a.text}\n")
            failed += [f"{a.key}|{n}" for n in names]
            continue
        bad = _send(channel, a, names, write)
        failed += [f"{a.key}|{n}" for n in bad]
        sent = [f"{a.key}|{n}" for n in names if n not in bad]
        if sent and unwritable is None:  # once a write failed, the next ones would too: send the rest, unrecorded
            try:
                alerts.record(state, sent, now=at)
            except OSError as exc:
                unwritable = type(exc).__name__
    return failed, unwritable


def _send(channel: Channel, alert: Alert, names: list[str], write: Callable[[str], object]) -> list[str]:
    """Send through each named channel; returns the ones that failed."""
    bad = [n for n in names if not channel.send_to(n, alert.text)]
    if not bad:
        write(f"alert: {alert.text}\n")
    elif len(bad) == len(names):
        write(f"alert NOT sent: {alert.text}\n")
    else:
        sent = ", ".join(n for n in names if n not in bad)
        write(f"alert sent ({sent}), NOT sent ({', '.join(bad)}): {alert.text}\n")
    return bad
