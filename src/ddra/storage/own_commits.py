"""Whether a commit is one the service pushed: read from the action ledger's recorded result shas.

Here in storage so the inbox processor can ask without importing the publish layer (tests/unit/test_layering.py).
"""

from ddra.storage.db import Conn


def is_our_commit(conn: Conn, sha: str) -> bool:
    """The event router ignores pushes of commits we made ourselves."""
    return conn.execute("SELECT 1 FROM action_ledger WHERE result_sha = %s", (sha,)).fetchone() is not None
