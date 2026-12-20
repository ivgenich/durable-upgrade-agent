"""A read-only database connection: every transaction on it is read-only, so any write fails in Postgres itself."""

import re
from urllib.parse import unquote, urlsplit

import psycopg

from ddra.storage.db import Conn, connect
from ddra.storage.migrate import MigrationError, check
from ddra.storage.schema_adopt import AdoptionError

CONNECT_TIMEOUT_S = 5
# Doctor must never hold up the service: a slow read gives up, a lock is never waited for long, and a session left
# inside a transaction (doctor killed half-way) is ended by Postgres.
SESSION = {
    "default_transaction_read_only": "on",
    "statement_timeout": "10s",
    "lock_timeout": "2s",
    "idle_in_transaction_session_timeout": "30s",
}


def open_read_only(url: str) -> Conn:
    """Connect, then set SESSION and commit it, so it holds for the session. A write (INSERT, UPDATE, DELETE, DDL,
    nextval) then fails with `cannot execute ... in a read-only transaction`. Read-only does not block advisory
    locks (pg_advisory_lock is a function, not a write); doctor takes none, and calls no code that does."""
    conn = connect(url, connect_timeout=CONNECT_TIMEOUT_S)
    try:
        for name, value in SESSION.items():
            conn.execute(f"SET {name} = '{value}'")  # constants above, never input
        conn.commit()
    except psycopg.Error:
        conn.close()
        raise
    return conn


UNUSABLE = "the database URL could not be used"
MIN_SECRET = 4  # a shorter password cannot be told apart from ordinary text: the whole message is withheld
_KEY_VALUE = re.compile(r"(password\s*=\s*)('(?:[^'\\]|\\.)*'|[^\s]+)", re.IGNORECASE)
_USERINFO = re.compile(r"(://[^:/@\s]*:)[^@\s]*@")


def _url_password(url: str) -> str:
    """The password of a `scheme://user:password@host...` URL as libpq takes it: everything between `user:` and the
    LAST `@`. urlsplit stops at the first `#`, `?` or `/`, so it misses part of a password holding one."""
    if "://" not in url:
        return ""
    userinfo, at, _ = url.split("://", 1)[1].rpartition("@")
    return userinfo.partition(":")[2] if at else ""


def _secrets(url: str) -> tuple[list[str], list[str]] | None:
    """(every form the password may take in a message, the raw passwords), or None when the URL cannot be read well
    enough to be sure. The forms: as libpq reads it, percent-decoded, each piece and prefix of it split at `#`, `?`
    and `/` (psycopg may quote only a piece), urlsplit's reading, and any key=value `password=`."""
    raw = [_url_password(url)]
    try:
        raw.append(urlsplit(url).password or "")
    except ValueError:
        return None
    raw += [v for m in _KEY_VALUE.finditer(url) for v in (m.group(2), m.group(2).strip("'"))]
    raw = [r for r in raw if r]
    found: list[str] = []
    for secret in raw:
        found += [secret, unquote(secret)]
        cuts = [m.start() for m in re.finditer(r"[#?/]", secret)]
        found += [secret[:c] for c in cuts] + re.split(r"[#?/]", secret)
    found = [f for f in found if f]
    if any(len(f) < MIN_SECRET for f in found):
        return None
    return sorted(set(found), key=len, reverse=True), raw


def _still_there(text: str, raw: list[str]) -> bool:
    """The last check: any MIN_SECRET-long piece of a password (or of its decoded form) left in the text."""
    for secret in raw:
        for form in {secret, unquote(secret)}:
            if any(form[i : i + MIN_SECRET] in text for i in range(len(form) - MIN_SECRET + 1)):
                return True
    return False


def one_line(exc: Exception, url: str) -> str:
    """The error on one line, with the database URL's password taken out. psycopg can quote the URL itself (for
    example `invalid percent-encoded token: "<password>%zz"`), so every form of the password is removed, then any
    `password=...` and `user:...@` left. When that cannot be done with certainty, or any 4-character piece of the
    password is still in the text, only UNUSABLE is said."""
    lines = str(exc).splitlines()
    primary = exc.diag.message_primary if isinstance(exc, psycopg.Error) and exc.diag is not None else None
    text = primary or (lines[0] if lines else type(exc).__name__)
    read = _secrets(url)
    if read is None:
        return UNUSABLE
    forms, raw = read
    for secret in forms:
        text = text.replace(secret, "***")
    text = _USERINFO.sub(r"\1***@", _KEY_VALUE.sub(r"\1***", text))
    return UNUSABLE if _still_there(text, raw) else text[:300]


MIGRATE = "stop the service, run `ddra-admin migrate`"


def schema_note(conn: Conn, url: str) -> str:
    """Empty when the schema is what this code expects; else why the database lines are not read.
    storage/migrate.check changes nothing and takes no lock."""
    try:
        pending = check(conn)
    except (MigrationError, AdoptionError) as exc:
        conn.rollback()
        return f"the database is newer than this code, or its migrations differ: {one_line(exc, url)}"
    except psycopg.Error as exc:
        conn.rollback()
        return f"the migrations could not be read: {one_line(exc, url)}"
    conn.rollback()
    if pending:
        return f"{len(pending)} migrations pending (or the database is newer than this code)"
    return ""
