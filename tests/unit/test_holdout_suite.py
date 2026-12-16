"""The hold-out suite (benchmarks/holdout): mined cases kept out of all gate tuning. Offline checks only."""

from pathlib import Path

from ddra.bench import cases_cli, run_cli
from ddra.bench.real.manifest import load_manifest
from ddra.bench.real.suite import list_real_cases

BENCHMARKS = Path(__file__).resolve().parents[2] / "benchmarks"


def _repo(url: str) -> str:
    return url.removeprefix("https://github.com/").lower()


def test_holdout_suite_is_registered_for_run_and_validate() -> None:
    assert run_cli.SUITES["holdout"] is list_real_cases
    assert "holdout" in cases_cli.VALIDATORS


def test_holdout_cases_are_mined_and_share_no_repo_with_the_real_suite() -> None:
    holdout = load_manifest(BENCHMARKS / "holdout")
    real = load_manifest(BENCHMARKS / "real")
    assert holdout.cases, "the hold-out suite is empty"
    assert all(e.source == "mined" for e in holdout.cases)
    assert not holdout.source.archive_sha256  # no DepBench case, so no archive
    used = {_repo(e.repo_url) for e in real.cases if e.repo_url}
    used |= {e.task_id.split("__")[0].lower() + "/" + e.task_id.split("__")[1].lower() for e in real.cases
             if e.source == "depbench"}  # fmt: skip
    used |= {"/".join(r.task_id.removeprefix("mined__").split("__")[:2]).lower() for r in real.rejected}
    repos = [_repo(e.repo_url) for e in holdout.cases]
    assert not set(repos) & used
    assert all(e.license in {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "0BSD"} for e in holdout.cases)
    assert len(repos) - len(set(repos)) <= len(repos) // 2  # at most 2 per repo, as the miner allows


def test_holdout_2_has_hidden_tests_everywhere_and_shares_no_repo() -> None:
    second = load_manifest(BENCHMARKS / "holdout-2")
    assert second.cases, "the hold-out 2 suite is empty"
    assert all(e.source == "mined" and e.hidden_tests is True for e in second.cases)
    assert not second.source.archive_sha256
    used = set()
    for suite in ("real", "holdout"):
        m = load_manifest(BENCHMARKS / suite)
        used |= {_repo(e.repo_url) for e in m.cases if e.repo_url}
        used |= {"/".join(e.task_id.split("__")[:2]).lower() for e in m.cases if e.source == "depbench"}
        used |= {"/".join(r.task_id.removeprefix("mined__").split("__")[:2]).lower() for r in m.rejected}
    repos = [_repo(e.repo_url) for e in second.cases]
    assert len(repos) == len(set(repos))  # one case per repository
    assert not set(repos) & used
    assert all(e.license in {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "0BSD"} for e in second.cases)
