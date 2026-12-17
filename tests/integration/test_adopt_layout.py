"""Adoption compares more than column names and base types: each hand change below must block adoption.

Each case changes a table of a migrated database, then deletes schema_migrations, so the next start sees a
database from before migrations. Running the baseline cannot undo any of these changes, so adoption must refuse."""

import psycopg
import pytest

from ddra.storage.migrate import migrate
from ddra.storage.schema_adopt import AdoptionError

pytestmark = pytest.mark.integration
Conn = psycopg.Connection[tuple[object, ...]]

CASES = {
    "numeric precision": ("ALTER TABLE usage_records ALTER COLUMN usd TYPE numeric(10, 2)", "numeric(10,2)"),
    "collation": ('ALTER TABLE repair_runs ALTER COLUMN repo TYPE text COLLATE "C"', "collate=C"),
    "sequence step": ("ALTER SEQUENCE audit_events_id_seq INCREMENT BY 5", "audit_events_id_seq"),
    "trigger": (
        "CREATE FUNCTION ddra_test_noop() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NEW; END';"
        " CREATE TRIGGER ddra_test_hand_added BEFORE INSERT ON repair_runs"
        " FOR EACH ROW EXECUTE FUNCTION ddra_test_noop()",
        "ddra_test_hand_added",
    ),
    "row-level security": ("ALTER TABLE evidence ENABLE ROW LEVEL SECURITY", "rls=true"),
    "forced row-level security": ("ALTER TABLE evidence FORCE ROW LEVEL SECURITY", "force_rls=true"),
    "nullability": ("ALTER TABLE webhook_inbox ALTER COLUMN action SET NOT NULL", "not_null=true"),
    "default": ("ALTER TABLE webhook_inbox ALTER COLUMN attempts SET DEFAULT 7", "default=7"),
}


@pytest.mark.parametrize("change", CASES.values(), ids=list(CASES))
def test_a_hand_change_blocks_adoption(conn: Conn, change: tuple[str, str]) -> None:
    statement, shown = change
    conn.execute(statement)
    conn.execute("DROP TABLE schema_migrations")
    conn.commit()
    with pytest.raises(AdoptionError, match="cannot be adopted") as err:
        migrate(conn)
    assert shown in str(err.value)
    assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone() == (0,)
