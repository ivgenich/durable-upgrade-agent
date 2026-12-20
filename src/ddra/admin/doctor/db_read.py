"""A read-only database connection: every transaction on it is read-only, so any write fails in Postgres itself."""

import re
from urllib.parse import unquote, urlsplit

import psycopg

from ddra.storage.db import Conn, connect

CONNECT_TIMEOUT_S = 5


def open_read_only(url: str) -> Conn:
    """Connect, then `SET default_transaction_read_only = on` and commit it, so it holds for the session. A write
    (INSERT, UPDATE, DELETE, DDL) then fails with `cannot execute ... in a read-only transaction`."""
    conn = connect(url, connect_timeout=CONNECT_TIMEOUT_S)
    try:
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
    except psycopg.Error:
        conn.close()
        raise
    return conn


UNUSABLE = "the database URL could not be used"
MIN_SECRET = 4  # a shorter password cannot be told apart from ordinary text: the whole message is withheld
_KEY_VALUE = re.compile(r"(password\s*=\s*)('(?:[^'\\]|\\.)*'|[^\s]+)", re.IGNORECASE)
_USERINFO = re.compile(r"(://[^:/@\s]*:)[^@\s]*@")


def _secrets(url: str) -> list[str] | None:
    """Every form the URL's password may take in a message (as written, percent-decoded, and a key=value
    `password=`), or None when the URL cannot be read well enough to be sure."""
    try:
        password = urlsplit(url).password
    except ValueError:
        return None
    found = [password, unquote(password)] if password else []
    for match in _KEY_VALUE.finditer(url):
        found += [match.group(2), match.group(2).strip("'")]
    found = [s for s in found if s]
    if any(len(s) < MIN_SECRET for s in found):
        return None
    return sorted(set(found), key=len, reverse=True)


def one_line(exc: Exception, url: str) -> str:
    """The error on one line, with the database URL's password taken out. psycopg can quote the URL itself (for
    example `invalid percent-encoded token: "<password>%zz"`), so every form of the password is removed, then any
    `password=...` and `user:...@` left; when that cannot be done with certainty, only UNUSABLE is said."""
    lines = str(exc).splitlines()
    primary = exc.diag.message_primary if isinstance(exc, psycopg.Error) and exc.diag is not None else None
    text = primary or (lines[0] if lines else type(exc).__name__)
    secrets = _secrets(url)
    if secrets is None:
        return UNUSABLE
    for secret in secrets:
        text = text.replace(secret, "***")
    text = _USERINFO.sub(r"\1***@", _KEY_VALUE.sub(r"\1***", text))
    return text[:300]
