"""Discovery end to end over recorded GitHub answers: who is registered, why the others are not. No network."""

from datetime import UTC, datetime

from ddra.shadow import discover
from tests.unit.shadow.conftest import RecordedGh

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def test_discovery_registers_one_frozen_case(recorded_gh: RecordedGh) -> None:
    found, stats = discover.discover(recorded_gh, now=NOW, log=lambda _l: None)
    assert len(found) == 1
    case = found[0]
    assert case.repo == "example/good"
    assert case.ecosystem == "npm"
    assert case.failing_checks == ["test (20)"]
    assert case.licence == "MIT"
    assert case.discovered_at == "2026-12-16T12:00:00Z"
    assert case.case_id == f"example/good#{case.pr}@{case.head_sha[:12]}"
    assert (case.package, case.from_version, case.to_version) in {("ky", "1.2.0", "2.0.0"), ("got", "13.0.0", "14.0.0")}
    assert stats.registered == 1
    assert stats.seen == 7  # the same page came back for all 8 queries; each PR counted once
    reasons = stats.reasons
    assert reasons["a commit not by Dependabot (someone already pushed)"] == 1
    assert reasons["title names no single package (a grouped update)"] == 1
    assert reasons["licence GPL-3.0 not allowed"] == 1
    assert reasons["another PR of the same repository came first"] == 1
    assert reasons["head checks SUCCESS"] == 1
    assert reasons["no failed check is a test job"] == 1
    # the check runs are read before the compare: the lint-only PR costs one REST request
    lint = [a for a in recorded_gh.asked if a.startswith("repos/example/lint/")]
    assert lint == ["repos/example/lint/commits/2222222222222222222222222222222222222222/check-runs?per_page=100"]
    assert all(not a.startswith(("repos/example/human", "repos/example/gpl")) for a in recorded_gh.asked)


def test_known_prs_and_the_screen_cap(recorded_gh: RecordedGh) -> None:
    found, stats = discover.discover(recorded_gh, now=NOW, known={"example/good#5", "example/good#6"},
                                     log=lambda _l: None)  # fmt: skip
    assert found == []
    assert stats.reasons["already in the ledger"] == 2
    found, stats = discover.discover(recorded_gh, now=NOW, max_screen=0, log=lambda _l: None)
    assert found == []
    assert stats.screened == 0
    assert stats.reasons["over the per-pass screen cap"] == 2  # example/good and example/lint


def test_a_repository_with_a_case_in_the_ledger_is_skipped(recorded_gh: RecordedGh) -> None:
    found, stats = discover.discover(recorded_gh, now=NOW, known_repos={"Example/Good"}, log=lambda _l: None)
    assert found == []
    assert stats.reasons[discover.REPO_IN_LEDGER] == 2  # both open PRs of example/good, before any REST read
    assert not any(a.startswith("repos/example/good/") for a in recorded_gh.asked)
    assert stats.reasons["no failed check is a test job"] == 1  # example/lint is still screened
