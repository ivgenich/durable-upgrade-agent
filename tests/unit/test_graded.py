"""Which real cases have hidden tests (pinned), the check when a case is built, and the split of the figures."""

import json
from pathlib import Path
from typing import cast

import pytest

from ddra.bench.graded import Graded, Split, hidden_tests, repo_of, split
from ddra.bench.real.case import RealCase
from ddra.bench.real.manifest import Entry
from ddra.bench.real.suite import ManifestDriftError, check_hidden

REPO = Path(__file__).resolve().parents[2]

# The human fix changed no test file: 10 of the 11 mined cases and 3 DepBench tasks (no test patch, or an empty
# one). Checked against the built cases (case/hidden is empty) and the upstream diffs, Dec 2026.
VISIBLE_ONLY = {
    "mightyiam__eslint-config-love__2178",
    "reearth__resium__625",
    "typescript-eslint__tslint-to-eslint-config__1192",
    "mined__crowdin__crowdin-api-client-js__700",
    "mined__n8Guy__patina__71",
    "mined__eengelking__podium__11",
    "mined__mcollina__borp__55",
    "mined__tldr-pages__tldr-translation-pairs-gen__161",
    "mined__paulchiu__poe-editor__601",
    "mined__mrcgrtz__create-security-txt__105",
    "mined__ruslanlap__pagespeed-insights-mcp__177",
    "mined__nonagenticai__rust-test-executor__25",
    "mined__Kit__kit-cli__50",
}


def test_the_13_real_cases_without_hidden_tests_are_pinned() -> None:
    marks = hidden_tests(REPO / "benchmarks/real")
    assert len(marks) == 30
    assert {c for c, has in marks.items() if not has} == VISIBLE_ONLY


def test_only_one_hold_out_case_has_hidden_tests() -> None:
    marks = hidden_tests(REPO / "benchmarks/holdout")
    assert {c for c, has in marks.items() if has} == {"mined__raphaelpor__katt__31"}
    assert len(marks) == 5


class _Built:
    def __init__(self, files: tuple[str, ...]) -> None:
        self.hidden_files = files


def _entry(hidden: bool | None) -> Entry:
    return Entry(
        task_id="a__b__1",
        package="p",
        old_version="1",
        new_version="2",
        image="node:20@sha256:" + "0" * 64,
        license="MIT",
        set="trigger",
        hidden_tests=hidden,
    )


def test_building_a_case_checks_the_mark() -> None:
    assert check_hidden(_entry(True), cast(RealCase, _Built(("test/a.js",)))) is not None
    assert check_hidden(_entry(False), cast(RealCase, _Built(()))) is not None
    assert check_hidden(_entry(None), cast(RealCase, _Built(()))) is not None  # not recorded yet: no check
    with pytest.raises(ManifestDriftError, match="hidden_tests: manifest True, built case False"):
        check_hidden(_entry(True), cast(RealCase, _Built(())))
    with pytest.raises(ManifestDriftError, match="hidden_tests: manifest False, built case True"):
        check_hidden(_entry(False), cast(RealCase, _Built(("test/a.js",))))


def test_split_gives_a_rate_only_where_a_wrong_patch_can_be_seen() -> None:
    hidden = {"h1": True, "h2": True, "v1": False}
    rows = [
        Graded("h1", "incorrect", True),
        Graded("h1", "correct", False, agent_unfinished=True),
        Graded("h2", "correct", True),
        Graded("h2", "no_patch", False),
        Graded("v1", "correct", True),
        Graded("v1", "correct", True),
        Graded("v1", "incorrect", False),
    ]
    s = split(rows, hidden)
    assert (s.cases, s.graded.accepted, s.graded.accepted_wrong) == (2, 2, 1)
    assert (s.correct_rejected.k, s.correct_rejected.n, s.correct_rejected_unfinished) == (1, 2, 1)
    assert (s.incorrect_accepted.k, s.incorrect_accepted.n) == (1, 1)
    assert (s.visible_only_cases, s.visible_only_patches, s.visible_only_accepted) == (1, 3, 2)


def test_two_cases_of_one_repository_are_one_unit() -> None:
    rows = [
        Graded("o__a__1", "incorrect", True),
        Graded("o__a__2", "incorrect", True),
        Graded("mined__o__b__3", "correct", True),
        Graded("o__c__4", "correct", True),
    ]
    s = split(rows, {r.case_id: True for r in rows})
    assert (s.graded.cases, s.by_repo.cases) == (4, 3)
    assert (s.by_repo.accepted_wrong, s.by_repo.accepted) == (s.graded.accepted_wrong, s.graded.accepted) == (2, 4)
    assert (s.graded.cases_wrong_any, s.by_repo.cases_wrong_any) == (2, 1)
    assert (s.by_repo.seed, s.by_repo.resamples) == (s.graded.seed, s.graded.resamples)


@pytest.mark.parametrize(
    ("case", "repo"),
    [
        ("jo-sm__stylelint_d__185", "jo-sm/stylelint_d"),
        ("mined__mrcgrtz__geld-cli__104", "mrcgrtz/geld-cli"),
        ("another-shape", "another-shape"),
    ],
)
def test_the_repository_of_a_case(case: str, repo: str) -> None:
    assert repo_of(case) == repo


def test_split_refuses_a_case_with_no_mark() -> None:
    with pytest.raises(ValueError, match="no hidden_tests entry for x"):
        split([Graded("x", "correct", True)], {"h": True})


def _model_records() -> list[dict[str, object]]:
    runs = {"real-sonnet-5-5-run2", "real-sonnet-5-5-run3", "real-sonnet-5-5-run4"}
    rows = (REPO / "results/ablation/ablation-v1.records.jsonl").read_text(encoding="utf-8").splitlines()
    return [r for r in map(json.loads, rows) if r["dataset"] in runs]


def _graded(config: str) -> Split:
    recs = _model_records()
    rows = [
        Graded(str(r["case_id"]), str(r["label"]), cast(dict[str, bool], r["accepted"])[config] is True) for r in recs
    ]
    return split(rows, hidden_tests(REPO / "benchmarks/real"))


@pytest.mark.parametrize("config", ["C0", "L-vis", "L-int", "L-imp", "T", "S", "N"])
def test_docs_figures_on_the_17_cases_with_hidden_tests(config: str) -> None:
    """docs/EVALUATION.md, "Ablation": on the 17 cases every configuration gives the same decisions."""
    s = _graded(config)
    g = s.graded
    assert (s.cases, g.attempts, g.accepted, g.accepted_wrong) == (17, 51, 30, 10)
    assert [round(x, 2) for x in g.ratio_interval] == [0.07, 0.63]
    assert (g.cases_accepted_any, g.cases_wrong_any, g.cases_wrong_all) == (10, 4, 3)
    assert (s.correct_rejected.k, s.correct_rejected.n) == (3, 23)
    assert (s.incorrect_accepted.k, s.incorrect_accepted.n) == (10, 10)
    accepted_off = {"C0": 14, "L-vis": 14, "L-int": 14, "S": 14, "L-imp": 31, "T": 31, "N": 31}[config]
    assert (s.visible_only_cases, s.visible_only_patches, s.visible_only_accepted) == (13, 37, accepted_off)
