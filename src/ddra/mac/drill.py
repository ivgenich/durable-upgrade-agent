"""A restore drill: back up a database, restore the dump into a new one, compare the row count of every table.

The record names databases only (no host, user or password) and is written as JSON, e.g. to
results/ops/restore-drill-<date>.json.
"""

import hashlib
import platform
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ddra.mac import backup
from ddra.mac.backup import Tools


def run(
    source_url: str, target_db: str, work: Path, *, tools: Tools = backup.LOCAL, run: backup.Run = backup.run_tool
) -> dict[str, Any]:
    started = time.monotonic()
    now = datetime.now(UTC)
    before = backup.row_counts(source_url)
    dump = backup.backup(source_url, work, now=now, keep=1, tools=tools, run=run)
    dumped_s = time.monotonic() - started
    target_url = backup.parse(source_url).with_db(target_db).full()
    backup.restore(dump, target_url, tools=tools, run=run)
    after = backup.row_counts(target_url)
    tables = {t: {"source": before.get(t), "restored": after.get(t)} for t in sorted(set(before) | set(after))}
    mismatched = [t for t, c in tables.items() if c["source"] != c["restored"]]
    return {
        "drill": "backup, restore into a new database, compare row counts of every table",
        "date_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_db": backup.parse(source_url).dbname,
        "target_db": target_db,
        "tools": "pg_dump -Fc / pg_restore" + (" inside the compose Postgres container" if tools.prefix else ""),
        "client_os": platform.system(),
        "dump_bytes": dump.stat().st_size,
        "dump_sha256": hashlib.sha256(dump.read_bytes()).hexdigest(),
        "backup_s": round(dumped_s, 2),
        "total_s": round(time.monotonic() - started, 2),
        "tables": len(tables),
        "rows_source": sum(c["source"] or 0 for c in tables.values()),
        "rows_restored": sum(c["restored"] or 0 for c in tables.values()),
        "mismatched_tables": mismatched,
        "passed": not mismatched and bool(tables),
        "per_table": tables,
    }
