"""Upgrade a database an older release made with its own code (tests/upgrade/old_seed.py).

- the last release to this tree: what the next release's operators will do;
- v0.3.0 to v0.4.0, both from their tags: the upgrade docs/UPGRADING.md describes, with migration 0004.

An upgrade in CI, with a fake GitHub, a fake sandbox and a scripted model. It is not an upgrade of a real host: no
service manager, no real settings, no database that ran for weeks.
"""

from collections.abc import Callable

import pytest

from tests.upgrade import contents, in_flight
from tests.upgrade.conftest import Seeded
from tests.upgrade.release_code import Code

pytestmark = pytest.mark.integration
Release = Callable[[str], Code]
Seed = Callable[[Code], Seeded]
STEPS = [("last", "tree"), ("v0.3.0", "v0.4.0")]


def _pair(step: tuple[str, str], release: Release, tree: Code) -> tuple[Code, Code]:
    return release(step[0]), tree if step[1] == "tree" else release(step[1])


@pytest.mark.parametrize("step", STEPS, ids="-to-".join)
def test_the_upgrade_keeps_every_row_and_the_run_in_flight(
    seed: Seed, release: Release, tree: Code, step: tuple[str, str], new_db: Callable[[], str]
) -> None:
    old, new = _pair(step, release, tree)
    seeded = seed(old)
    before = contents.columns(seeded.url)
    held = contents.rows(seeded.url, before)
    assert [t for t in held if t[0] == contents.OURS and not held[t]] == []  # a new table: seed it in old_seed.py

    code, out = new.migrate(seeded.url)
    assert code == 0, out
    assert contents.lost(before, contents.columns(seeded.url)) == []
    after = contents.rows(seeded.url, before)
    assert [t for t in held if after[t] != held[t]] == []

    fresh = new_db()
    assert new.migrate(fresh)[0] == 0
    assert contents.layout(seeded.url) == contents.layout(fresh)  # every index of the new release included

    if new.workflow_version == old.workflow_version:
        in_flight.finishes(seeded, new)
    else:
        in_flight.is_retired(seeded, new, new.workflow_version)


def test_a_new_workflow_version_retires_the_run_in_flight(seed: Seed, release: Release, tree: Code) -> None:
    """The next bump, whether or not this tree has one: a version name no release had."""
    seeded = seed(release("last"))
    assert tree.migrate(seeded.url)[0] == 0
    in_flight.is_retired(seeded, tree, "ddra-upgrade-test-next")


@pytest.mark.parametrize("step", STEPS, ids="-to-".join)
def test_the_way_back_is_the_backup(
    seed: Seed,
    release: Release,
    tree: Code,
    step: tuple[str, str],
    new_db: Callable[[], str],
    pg_container: str,
) -> None:
    """The old release refuses the migrated database. On its own backup, restored, it goes on with the same rows and
    the same run in flight."""
    old, new = _pair(step, release, tree)
    seeded = seed(old)
    before = contents.columns(seeded.url)
    held = contents.rows(seeded.url, before)
    dump = old.script("old_backup.py", "backup", seeded.url, str(seeded.work.parent / "backups"), pg_container)
    assert new.migrate(seeded.url)[0] == 0

    code, out = old.migrate(seeded.url)
    if new.migrations == old.migrations:
        assert code == 0, out  # no migration between the two: the old code may go on with the same database
    else:
        assert code == 1, out
        assert "newer than this code knows" in out

    restored = new_db()
    old.script("old_backup.py", "restore", restored, dump, pg_container)
    assert contents.columns(restored) == before
    assert contents.rows(restored, before) == held
    code, out = old.migrate(restored)
    assert code == 0, out
    in_flight.finishes(seeded, old, restored)
