"""v0.3.0 to v0.4.0 when a pull request has two active runs, the repo in two letter cases: the steps in
docs/UPGRADING.md. v0.4.0 refuses and changes nothing, v0.3.0 goes on until one run has ended, the retry works."""

from collections.abc import Callable

import psycopg
import pytest

from tests.faults.humans import REPO
from tests.integration import upgrade_worker as w
from tests.upgrade import contents, in_flight
from tests.upgrade.conftest import Seeded
from tests.upgrade.release_code import Code

pytestmark = pytest.mark.integration
NEW_INDEXES = {"repair_runs_one_active_per_pr_lower", "audit_events_run_kind", "audit_events_no_run"}


def _applied(url: str) -> list[int]:
    with psycopg.connect(url) as conn:
        return [int(str(v)) for (v,) in conn.execute("SELECT version FROM schema_migrations ORDER BY 1").fetchall()]


def test_two_spellings_stop_the_upgrade_until_one_run_ends(
    seed: Callable[[Code], Seeded], release: Callable[[str], Code]
) -> None:
    old, new = release("v0.3.0"), release("v0.4.0")
    seeded = seed(old)
    clash = old.script("case_clash.py", seeded.url, REPO.title(), str(w.PR))
    layout, before = contents.layout(seeded.url), contents.columns(seeded.url)
    held = contents.rows(seeded.url, before)

    code, out = new.migrate(seeded.url)
    assert code == 1, out
    assert "migration 0004_repo_case stopped: pull requests with more than one active run" in out
    assert clash in out
    assert seeded.flight in out
    assert _applied(seeded.url) == [1, 2, 3]
    assert contents.layout(seeded.url) == layout
    assert contents.changed_rows(held, contents.rows(seeded.url, before)) == ""

    assert old.migrate(seeded.url)[0] == 0  # v0.3.0 starts on it again, as the refusal's hint says
    in_flight.finish(seeded, old)
    held = contents.rows(seeded.url, before)

    code, out = new.migrate(seeded.url)
    assert code == 0, out
    assert _applied(seeded.url) == [1, 2, 3, 4]
    assert contents.changed_rows(held, contents.rows(seeded.url, before)) == ""
    after = contents.layout(seeded.url)
    assert contents.gone(layout, after) == {("index", "repair_runs", "repair_runs_one_active_per_pr")}
    assert {row[2] for row in after - layout} == NEW_INDEXES
