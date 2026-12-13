"""The drainer's periodic pass runs the inbox sweep: exhausted deliveries go dead, old processed rows go."""

import pytest

from ddra.app.drainer import Drainer
from ddra.publish.ledger import Conn
from ddra.storage import inbox
from ddra.storage.inbox_processor import MAX_ATTEMPTS
from tests.app.test_service import StubEngine, _db_url

pytestmark = pytest.mark.integration


def test_sweep_inbox_marks_dead_and_deletes_old(conn: Conn) -> None:
    for delivery in ("stuck", "old"):
        inbox.store(conn, delivery_id=delivery, event="ping", payload={"repository": {"full_name": "o/r"}})
    conn.execute(
        "UPDATE webhook_inbox SET attempts = %s, claimed_at = now() - interval '1 hour' WHERE delivery_id = 'stuck'",
        (MAX_ATTEMPTS,),
    )
    conn.execute("UPDATE webhook_inbox SET processed_at = now() - interval '30 days' WHERE delivery_id = 'old'")
    conn.commit()
    swept = Drainer(_db_url(conn), StubEngine(), inbox_retention_days=7).sweep_inbox()
    assert (swept.dead, swept.deleted) == (["stuck"], 1)
    row = conn.execute("SELECT dead_at IS NOT NULL FROM webhook_inbox WHERE delivery_id = 'stuck'").fetchone()
    assert row == (True,)
