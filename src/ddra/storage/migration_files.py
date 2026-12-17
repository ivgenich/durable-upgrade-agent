"""The migration files shipped with the code: src/ddra/storage/migrations/NNNN_name.sql, numbered from 0001 with no gap.

The sha256 is of the file's bytes. An applied migration whose file later changes is refused (storage/migrate.py).
"""

import hashlib
import re
from dataclasses import dataclass
from importlib.resources import files

PACKAGE = "ddra.storage.migrations"
_NAME = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str
    sha256: str


def from_bytes(version: int, name: str, raw: bytes) -> Migration:
    return Migration(version, name, raw.decode(), hashlib.sha256(raw).hexdigest())


def load(package: str = PACKAGE) -> list[Migration]:
    """Every migration, ordered by version. A bad name or a gap in the numbers is a bug in the code: raise."""
    found: list[Migration] = []
    for entry in files(package).iterdir():
        if not entry.name.endswith(".sql"):
            continue
        m = _NAME.match(entry.name)
        if m is None:
            raise ValueError(f"migration file {entry.name!r}: expected NNNN_name.sql")
        found.append(from_bytes(int(m.group(1)), m.group(2), entry.read_bytes()))
    found.sort(key=lambda mig: mig.version)
    for expected, mig in enumerate(found, start=1):
        if mig.version != expected:
            raise ValueError(f"migration numbers must run 0001, 0002, ... with no gap; found {mig.version:04d}")
    return found
