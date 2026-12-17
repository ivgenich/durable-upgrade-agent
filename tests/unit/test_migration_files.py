"""The shipped migration files: numbered with no gap, and the baseline is the schema main applied before migrations."""

import re
from pathlib import Path

from ddra.storage.migration_files import load

MAIN_SCHEMA = Path(__file__).parents[1] / "integration" / "schema_before_migrations.sql"


def _statements(sql: str) -> list[str]:
    """The SQL with comments and spacing taken out (this file has no `--` inside a string)."""
    code = "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())
    return [" ".join(s.split()) for s in code.split(";") if s.strip()]


def test_versions_run_from_one_with_no_gap() -> None:
    assert [m.version for m in load()] == list(range(1, len(load()) + 1))


def test_the_baseline_is_mains_schema_statement_for_statement() -> None:
    baseline = load()[0]
    assert (baseline.version, baseline.name) == (1, "baseline")
    assert _statements(baseline.sql) == _statements(MAIN_SCHEMA.read_text())
    assert _statements(baseline.sql)  # not vacuous
