"""`ddra-bench ablate --mode today`: the committed file, its human-fix input, and the re-check of one record."""

import json
from pathlib import Path

import pytest

from ddra.bench.ablation import today, today_clean
from ddra.bench.ablation.items import case_kinds
from ddra.bench.real.manifest import load_manifest
from ddra.bench.site import clean
from ddra.bench.site.evidence import collect
from tests.helpers import needs_real_cases

REPO = Path(__file__).resolve().parents[2]
COMMITTED = json.loads((REPO / today.DEFAULT).read_text(encoding="utf-8"))


def test_committed_file_says_in_sample_and_keeps_run_time_numbers() -> None:
    assert COMMITTED["in_sample"] == today.IN_SAMPLE
    m = COMMITTED["model_patches"]
    assert m["group"] == today.MODEL_GROUP
    assert m["records"] == 90
    then, now = m["at_run_time"], m["today"]
    assert (then["fa_among_accepted"]["k"], then["fa_among_accepted"]["n"]) == (10, 44)
    assert (then["correct_rejected"]["k"], then["incorrect_accepted"]["k"]) == (24, 10)
    assert (now["correct_rejected"]["k"], now["correct_rejected"]["n"]) == (7, 58)
    assert (now["incorrect_accepted"]["k"], now["incorrect_accepted"]["n"]) == (7, 12)
    assert (now["fa_among_accepted"]["k"], now["fa_among_accepted"]["n"]) == (7, 58)
    # No static gate stops a correct model patch today: the 7 left are runs where the agent did not finish.
    assert now["correct_rejected_why"] == {"agent_did_not_finish": 7, "static_gate": 0, "tests": 0}
    assert then["correct_rejected_why"] == {"agent_did_not_finish": 7, "static_gate": 17, "tests": 0}
    assert (then["cases_with_a_false_accept"], now["cases_with_a_false_accept"]) == (4, 3)
    # The default policy (approve_first): the warn-route findings reach the approver as a warning instead of a
    # block. Only react-element-to-jsx-string 305 changes (expected_value_changed, wrong in all 3 runs).
    af = m["today_approve_first"]
    assert (af["incorrect_accepted"]["k"], af["correct_rejected"]["k"], af["accepted"]) == (10, 7, 61)
    assert af["reach_approver_with_a_warning"] == {"correct": 0, "incorrect": 3}
    assert {tuple(c["warned_under_approve_first"]) for c in m["changed"] if c["today_approve_first"] != c["today"]} == {
        ("expected_value_changed",)
    }
    # Every record that changed is listed, and the list adds up to the change in accepted patches.
    gained = sum(1 for c in m["changed"] if c["today"] and not c["at_run_time"])
    lost = sum(1 for c in m["changed"] if c["at_run_time"] and not c["today"])
    assert then["accepted"] + gained - lost == now["accepted"]


def test_the_clean_reruns_are_rechecked_and_the_headline_does_not_move() -> None:
    """The wider expected_value_changed rule stops run C's algolia 305 patch and nothing else. The headline stays the
    gates as they ran: 8 of 25."""
    c = COMMITTED["clean_reruns"]
    assert today_clean.RUNS == clean.MODEL_RUNS
    assert c["in_sample"] == today_clean.IN_SAMPLE
    assert c["records"] == 64
    assert c["at_run_time"] == {"accepted": 25, "accepted_wrong": 8, "correct_rejected": 2}
    assert c["today"] == {"accepted": 24, "accepted_wrong": 7, "correct_rejected": 2}
    assert c["today_approve_first"] == {"accepted": 27, "accepted_wrong": 10, "correct_rejected": 2}
    assert [(x["dataset"], x["case_id"], x["label"], x["warned_under_approve_first"]) for x in c["changed"]] == [
        (
            "real-sonnet-5-5-v030-runC",
            "algolia__react-element-to-jsx-string__305",
            "incorrect",
            ["expected_value_changed"],
        )
    ]
    g = collect(REPO).clean.model.graded.graded
    assert (g.accepted_wrong, g.accepted) == (8, 25)


def test_the_only_tests_note_is_listed_and_never_blocks() -> None:
    """The note is true of wrong patches (algolia 305) and of a correct one (eslint-config-love 2178)."""
    rows = COMMITTED["model_patches"]["edit_only_tests"] + COMMITTED["clean_reruns"]["edit_only_tests"]
    seen = {(r["case_id"], r["label"]) for r in rows}
    assert ("algolia__react-element-to-jsx-string__305", "incorrect") in seen
    love = [r for r in rows if r["case_id"] == "mightyiam__eslint-config-love__2178"]
    assert love
    assert all(r["label"] == "correct" and r["accepted_today"] for r in love)


def test_human_fix_numbers_match_the_input_and_the_manifest() -> None:
    h = COMMITTED["human_fixes"]
    before = json.loads((REPO / today.HUMAN_BEFORE).read_text(encoding="utf-8"))
    tasks = {e.task_id for e in load_manifest(REPO / "benchmarks" / "real").cases}
    assert set(before["cases"]) == tasks
    assert h["cases"] == len(tasks) == 30
    assert h["before"]["stopped"]["k"] == sum(1 for c in before["cases"].values() if c) == 10
    assert h["before"]["code"] == before["code"] == "git:75498e7"
    assert h["today"]["stopped"]["k"] == len(h["today"]["codes"]) == 4
    # out_of_scope_edit blocks under both policies (crowdin 700); resium 609 lost untouched_importer (fix-g).
    af = h["today_approve_first"]
    assert af["stopped"]["k"] == len(af["blocking_codes"]) == 4
    assert af["blocking_codes"]["mined__crowdin__crowdin-api-client-js__700"] == ["out_of_scope_edit"]
    assert h["today"]["codes"]["reearth__resium__609"] == ["patch_too_large"]


def test_a_record_without_a_patch_body_is_kept_as_recorded() -> None:
    folder = REPO / "results/real-sonnet-5-5-run2"
    path = next(folder.glob("decaporg__decap-cms__5178__*.json"))
    r = today.regrade(REPO, "real-sonnet-5-5-run2", path, case_kinds(REPO))
    assert r.kept is not None
    assert "no patch body" in r.kept
    assert r.today == r.recorded


def test_a_record_with_no_edits_needs_no_case() -> None:
    folder = REPO / "results/real-sonnet-5-5-run2"
    for path in sorted(folder.glob("*.json")):
        if not json.loads(path.read_text(encoding="utf-8")).get("edited_files"):
            r = today.regrade(REPO, "real-sonnet-5-5-run2", path, case_kinds(REPO))
            assert r.kept is None
            assert r.today == r.recorded
            return
    pytest.skip("every record in run 2 has edits")


@pytest.mark.real
@needs_real_cases
def test_rebuild_matches_the_committed_file_where_the_cases_are_built() -> None:
    try:
        text = today.build(REPO)
    except today.CasesNotBuiltError:
        pytest.skip("the real cases are not built locally (ddra-bench cases fetch)")
    assert text == (REPO / today.DEFAULT).read_text(encoding="utf-8")
