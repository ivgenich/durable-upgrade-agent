"""`ddra-mac`: run ddra-serve on one Mac, for one person.

  install | uninstall | status   launchd agents: the service, nightly backup, daily summary, 5-minute alerts
  secrets set <name>             store a secret in the macOS Keychain from stdin (never echoed)
  secrets list                   which secrets the Keychain holds (names only)
  backup                         pg_dump -Fc into ~/Library/Application Support/ddra/backups, keep 14; then
                                 the off-host copy when DDRA_BACKUP_COPY_TO is set (`ddra-offhost`)
  restore <file> --to <db-url>   into a new, empty database
  drill --target-db <name>       backup + restore + compare row counts, as JSON
  report                         the last 24 hours
  notify                         the same as a macOS notification
  alert                          notify at once on a stuck run, runs that keep failing, spend over 80% of the cap,
                                 the service down, the database not reachable or refusing our settings, or a
                                 missing or stale off-host backup copy (when one is configured)

Nothing runs at import. Settings (database URL, daily cap) come from the same places as ddra-serve's.
"""

import argparse
import getpass
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from ddra.console.errors import plain_errors
from ddra.core import keychain, version
from ddra.core.config import Settings
from ddra.mac import alerts, backup, db_read, drill, launchd, notify, paths, report
from ddra.offhost import cli as offhost_cli
from ddra.offhost import status as offhost_status

Write = Callable[[str], object]


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ddra-mac", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    version.add_flag(p)
    sub = p.add_subparsers(dest="command", required=True)
    inst = sub.add_parser("install", help="render the launchd agents and load them")
    inst.add_argument("--dry-run", action="store_true", help="print the rendered plists; change nothing")
    sub.add_parser("uninstall", help="unload the launchd agents and remove their files")
    sub.add_parser("status", help="the agents' state and the service heartbeat")
    sec = sub.add_parser("secrets", help="secrets in the macOS Keychain")
    sec_sub = sec.add_subparsers(dest="action", required=True)
    put = sec_sub.add_parser("set", help="read the value from stdin")
    put.add_argument("name", choices=sorted(keychain.NAMES))
    sec_sub.add_parser("list", help="which names are stored (never the values)")
    for name in ("backup", "restore", "drill"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--database-url", default=None, help="default: DDRA_DATABASE_URL")
        cmd.add_argument(
            "--pg-docker", metavar="CONTAINER", help="run pg_dump/pg_restore inside this Postgres container"
        )
        if name == "backup":
            cmd.add_argument("--keep", type=int, default=backup.KEEP)
        if name == "restore":
            cmd.add_argument("file", type=Path)
            cmd.add_argument("--to", required=True, help="URL of the database to restore into (created if missing)")
        if name == "drill":
            cmd.add_argument("--target-db", required=True)
            cmd.add_argument("--out", type=Path, default=None, help="write the JSON record here")
            cmd.add_argument("--work", type=Path, default=None, help="where the dump goes (default: the state dir)")
    sub.add_parser("report", help="the last 24 hours")
    sub.add_parser("notify", help="the last 24 hours as a notification")
    sub.add_parser(
        "alert", help="notify on a stuck run, failing runs, high spend, the service down or a database problem"
    )
    return p


def _tools(container: str | None) -> backup.Tools:
    if container is None:
        return backup.Tools()
    # Inside the container its Postgres listens on 5432; PGPASSWORD is passed through by name, never by value.
    return backup.Tools(prefix=("docker", "exec", "-i", "-e", "PGPASSWORD", container), host="127.0.0.1:5432")


def _layout() -> launchd.Layout:
    return launchd.Layout(
        templates=paths.templates_dir(),
        agents_dir=paths.launch_agents_dir(),
        bin_dir=Path(sys.executable).parent,
        state_dir=paths.state_dir(),
        log_dir=paths.log_dir(),
    )


MULTI_LINE = frozenset({"github-private-key"})  # a PEM: read from a file, never typed


def _read_secret(name: str, stdin: TextIO) -> str:
    """From a pipe or file (`< app.pem`): everything up to EOF. From a terminal: getpass (no echo), which reads one
    line, so a multi-line secret is refused there instead of being stored cut after its first line."""
    if not stdin.isatty():
        return stdin.read().strip()
    if name in MULTI_LINE:
        raise SystemExit(f"{name} has several lines: pass it from the file, `ddra-mac secrets set {name} < key.pem`")
    return getpass.getpass("value (not shown): ").strip()


def _summary(settings: Settings, *, bounded: bool = False) -> report.Summary:
    """bounded: the alert pass's limits (mac/db_read.py). report, notify and status wait for a slow database."""
    return db_read.summary(settings.database_url, settings.budget_usd_per_day, bounded=bounded)


def _summary_or_why(settings: Settings, *, bounded: bool) -> tuple[report.Summary | None, alerts.Alert | None]:
    """The summary, or None and the alert that says why the database cannot be read; a hung database included
    (mac/db_read.py)."""
    return db_read.summary_or_alert(lambda: _summary(settings, bounded=bounded), restart="run ddra-mac install")


@plain_errors("ddra-mac")
def main(
    argv: list[str] | None = None,
    *,
    settings: Callable[[], Settings] = Settings,
    out: TextIO | None = None,
    stdin: TextIO | None = None,
    launchctl: launchd.Launchctl = launchd.run_launchctl,
    security: keychain.Runner = keychain.run_security,
    osascript: notify.Run = notify.run_osascript,
    layout: Callable[[], launchd.Layout] = _layout,
    alert_log: Callable[[], Path] = lambda: paths.state_dir() / "alerts-sent.json",
    backups_dir: Callable[[], Path] = paths.backups_dir,
) -> int:
    args = _parser().parse_args(argv)
    write = (out or sys.stdout).write
    cmd = args.command
    if cmd == "install":
        lay = layout()
        if args.dry_run:
            for label in launchd.AGENTS:
                write(f"--- {launchd.plist_path(lay, label)}\n{launchd.render(lay, label)}\n")
            return 0
        for line in launchd.install(lay, launchctl):
            write(line + "\n")
        return 0
    if cmd == "uninstall":
        for line in launchd.uninstall(layout(), launchctl):
            write(line + "\n")
        return 0
    if cmd == "status":
        for st in launchd.status(launchctl):
            detail = f"{st.state or '?'}, pid {st.pid or '-'}, last exit {st.last_exit or '-'}" if st.loaded else "-"
            write(f"{st.label}: {'loaded' if st.loaded else 'not loaded'} {detail}\n")
        try:
            write(report.service_line(_summary(settings())) + "\n")
        except Exception as exc:  # the database may be down: say so instead of a traceback
            why = "did not answer in time" if isinstance(exc, db_read.SLOW) else "not reachable"
            write(f"service: database {why} ({type(exc).__name__})\n")
        try:
            fields = offhost_status.safe_health_fields(backups_dir(), settings().backup_copy_max_age_h)
            write(f"off-host backup copy: {fields['offhost_backup']}\n")
        except Exception as exc:  # settings that do not load: say so instead of a traceback
            write(f"off-host backup copy: unknown ({type(exc).__name__})\n")
        return 0
    if cmd == "secrets":
        if args.action == "list":
            for name in keychain.NAMES:
                found = keychain.read(name, security) is not None
                write(f"{name}: {'stored' if found else 'missing'}\n")
            return 0
        keychain.write(args.name, _read_secret(args.name, stdin or sys.stdin), security)
        write(f"{args.name}: stored in the Keychain (service {keychain.SERVICE})\n")
        return 0
    if cmd in ("backup", "restore", "drill"):
        url = args.database_url or settings().database_url
        tools = _tools(args.pg_docker)
        if cmd == "backup":
            made = backup.backup(url, backups_dir(), keep=args.keep, tools=tools)
            write(f"backup: {made} ({made.stat().st_size} bytes)\n")
            return offhost_cli.copy_after_backup(made, settings(), backups_dir(), write)
        if cmd == "restore":
            backup.restore(args.file, args.to, tools=tools)
            write(f"restored {args.file.name} into {backup.parse(args.to).dbname}\n")
        else:
            work = args.work or paths.state_dir() / "drill"
            record = drill.run(url, args.target_db, work, tools=tools)
            text = json.dumps(record, indent=2) + "\n"
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(text)
            write(text)
            return 0 if record["passed"] else 1
        return 0
    cfg = settings()
    summary, down = _summary_or_why(cfg, bounded=cmd == "alert")
    # The "not configured" warning is not printed here (every 5 minutes); `status` and `backup` show it.
    offhost = offhost_cli.stale_alerts(cfg, backups_dir()) if cmd == "alert" else []
    if down is not None:  # no database: report, notify and alert still say so
        return _unreachable(cmd, [down, *offhost], write, osascript, alert_log)
    assert summary is not None
    if cmd == "report":
        write(report.as_text(summary) + "\n")
        return 0
    if cmd == "notify":
        ok = notify.notify(report.one_line(summary), run=osascript)
        write(("sent: " if ok else "notification failed: ") + report.one_line(summary) + "\n")
        return 0 if ok else 1
    # alert
    checked = alerts.check(summary, waiting_after_s=cfg.alert_waiting_h * 3600)
    return _notify_due([*checked, *offhost], write, osascript, alert_log())


def _unreachable(
    cmd: str, found: list[alerts.Alert], write: Write, osascript: notify.Run, alert_log: Callable[[], Path]
) -> int:
    """report: print it (exit 1). notify: send it as the day's line. alert: send it through the same repeat limit as
    every alert (the sent log is a local JSON file, so this works with the database down). `found[0]` is the
    database alert; an off-host copy alert may follow it."""
    alert = found[0]
    if cmd == "report":
        write(alert.text + "\n")
        return 1
    if cmd == "notify":
        ok = notify.notify(alert.text, run=osascript)
        write(("sent: " if ok else "notification failed: ") + alert.text + "\n")
        return 0 if ok else 1
    return _notify_due(found, write, osascript, alert_log())


def _notify_due(found: list[alerts.Alert], write: Write, osascript: notify.Run, log: Path) -> int:
    """Notify each alert that is due, then record the ones shown. A sent log that cannot be written does not stop
    the pass: every due alert is shown, then one more says so, and the exit is 1."""
    if (problem := alerts.state_problem(log)) is not None:
        write(f"warning: {problem}\n")
    now = time.time()
    shown = []
    for a in alerts.pending(found, log, now=now):
        ok = notify.notify(a.text, title="ddra alert", run=osascript)
        write(f"alert: {a.text}\n" if ok else f"alert NOT shown: {a.text}\n")
        if ok:
            shown.append(a.key)
    if not shown:
        return 0
    try:
        alerts.record(log, shown, now=now)
    except OSError as exc:
        bad = alerts.state_unwritable(log, type(exc).__name__)
        write(f"ddra-mac: {bad.text.removeprefix('ddra: ')}\n")
        notify.notify(bad.text, title="ddra alert", run=osascript)
        return 1
    return 0
