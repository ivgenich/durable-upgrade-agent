"""`ddra-offhost`: off-host backup copies (src/ddra/offhost/), on the Mac, a Linux host or in the compose image.

  copy [FILE] [--dir DIR]     encrypt FILE (default: the newest dump in DIR), copy it off the host, read it back,
                              compare, and record the result in DIR/offhost-copy.json
  fetch NAME --out DIR        download a copy, check it and decrypt it into DIR; then restore that dump as usual
  open FILE.enc --out DIR     the same for a copy you downloaded yourself

DIR defaults to DDRA_BACKUP_DIR, else the Mac layout's backups folder. `ddra-mac backup` runs the copy after each
dump when DDRA_BACKUP_COPY_TO is set. Settings come from the same places as ddra-serve's.
"""

import argparse
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from pydantic import ValidationError

from ddra.core import secret_files, settings_error, version
from ddra.core.config import Settings
from ddra.mac.alerts import Alert
from ddra.offhost import config, copy, envelope, status
from ddra.offhost.transport import CopyError

Write = Callable[[str], object]
RESTORE = "restore it with `ddra-mac restore`, or pg_restore in the compose stack"


def backup_dir() -> Path:
    return status.backup_dir_from(os.environ)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ddra-offhost", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    version.add_flag(p)
    sub = p.add_subparsers(dest="command", required=True)
    cp = sub.add_parser("copy", help="copy a dump off the host (default: the newest)")
    cp.add_argument("file", type=Path, nargs="?", default=None)
    cp.add_argument("--dir", type=Path, default=None, help="backups folder (default: DDRA_BACKUP_DIR or the Mac's)")
    fe = sub.add_parser("fetch", help="download, check and decrypt an off-host copy")
    fe.add_argument("name", help="ddra-<time>.dump.enc (or the dump name)")
    fe.add_argument("--out", type=Path, required=True, help="folder for the checked dump (not the backups folder)")
    op = sub.add_parser("open", help="check and decrypt a copy you downloaded yourself")
    op.add_argument("file", type=Path)
    op.add_argument("--out", type=Path, required=True)
    return p


def copy_after_backup(dump: Path, settings: Settings, where: Path, write: Write) -> int:
    """After a dump: copy it when configured, else record "not configured" and say so. 1 when the copy failed."""
    try:
        cfg = config.from_settings(settings)
    except CopyError as exc:
        status.record_error(where, str(exc))
        write(f"off-host copy FAILED: {exc}\n")
        return 1
    if cfg is None:
        dropped = status.record_off(where)
        write(f"off-host copy: warning, {status.dropped(where) if dropped else status.NOT_CONFIGURED}\n")
        return 0
    if cfg.warning:
        write(f"off-host copy: warning, {cfg.warning}\n")
    try:
        done = copy.send(dump, cfg, where)
    except (CopyError, envelope.EnvelopeError) as exc:
        write(f"off-host copy FAILED ({cfg.transport.describe()}): {exc}\n")
        return 1
    except Exception as exc:  # recorded by send; the local dump stays
        write(f"off-host copy FAILED ({cfg.transport.describe()}): unexpected error ({type(exc).__name__})\n")
        return 1
    write(
        f"off-host copy: {done.name} ({done.size} bytes, sha256 {done.sha256}) via {cfg.transport.describe()}, "
        "read back and matched\n"
    )
    return 0


def stale_alerts(settings: Settings, where: Path) -> list[Alert]:
    """For the alert agent: a missing or stale copy, when one is configured."""
    stale = status.safe_alert(where, settings.backup_copy_max_age_h)
    return [stale] if stale else []


def main(
    argv: list[str] | None = None, *, settings: Callable[[], Settings] = Settings, out: TextIO | None = None
) -> int:
    args = _parser().parse_args(argv)
    write = (out or sys.stdout).write
    try:
        secret_files.load()  # DDRA_BACKUP_S3_SECRET_ACCESS_KEY_FILE (the compose job)
    except secret_files.SecretFileError as exc:
        write(f"ddra-offhost: {exc}\n")
        return 1
    try:
        cfg = settings()
    except ValidationError as exc:
        write(f"ddra-offhost: bad setting: {settings_error.line(exc)}\n")
        return 1
    if args.command == "open":
        return _open(args.file, args.out, cfg, write)
    if args.command == "fetch":
        return _fetch(args.name, args.out, cfg, write)
    where = args.dir or backup_dir()
    dump = args.file or copy.newest_dump(where)
    if dump is None:
        write(f"copy: no ddra-*.dump in {where}\n")
        return 1
    return copy_after_backup(dump, cfg, where, write)


def _open(sealed: Path, out_dir: Path, settings: Settings, write: Write) -> int:
    if settings.backup_copy_key_file is None:
        write("open: set DDRA_BACKUP_COPY_KEY_FILE to the copy's key\n")
        return 1
    try:
        made = copy.open_file(sealed, settings.backup_copy_key_file, out_dir)
    except (CopyError, envelope.EnvelopeError) as exc:
        write(f"open REFUSED: {exc}\n")
        return 1
    except OSError as exc:  # a folder or file we cannot use: say so, no traceback
        write(f"open FAILED: local file error ({type(exc).__name__})\n")
        return 1
    write(f"checked and decrypted: {made} ({RESTORE})\n")
    return 0


def _fetch(name: str, out_dir: Path, settings: Settings, write: Write) -> int:
    try:
        cfg = config.from_settings(settings)
    except CopyError as exc:
        write(f"fetch: {exc}\n")
        return 1
    if cfg is None:
        write(f"fetch: {status.NOT_CONFIGURED}\n")
        return 1
    try:
        made = copy.fetch(cfg, name, out_dir)
    except (CopyError, envelope.EnvelopeError) as exc:
        write(f"fetch REFUSED: {exc}\n")
        return 1
    except OSError as exc:
        write(f"fetch FAILED: local file error ({type(exc).__name__})\n")
        return 1
    write(f"downloaded, checked and decrypted: {made} ({RESTORE})\n")
    return 0
