"""The full Proof block's numbers (docs/EVALUATION.md), pinned to the committed files, and the checks that keep them
honest. The README's short table is tested in test_headline.py."""

import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from ddra.bench.site.evidence import Evidence, collect
from ddra.bench.site.kills import LEGACY, junit_controls, load_kill_summaries
from ddra.bench.site.proof import proof_items, tuned_away
from ddra.bench.site.sources import SiteSourceError

from .conftest import REPO


def _items() -> dict[str, str]:
    return {i.title: i.text for i in proof_items(collect(REPO))}


def test_headline_comes_from_the_clean_runs() -> None:
    text = _items()["Why a human approves patches"]
    assert text.startswith(
        "On the 17 of 30 real cases graded by hidden tests, 8 of 25 accepted model patches were wrong: they passed "
        "every gate and failed the hidden tests."
    )
    assert "3 runs from tag v0.3.0 (code_version git:v0.3.0)" in text
    assert "run A on the 17 cases with hidden tests, run B on the 17 cases with hidden tests, run C on all 30" in text
    assert "Per run: A 2 of 8, B 2 of 8, C 4 of 9." in text
    assert "The gates are v0.3.0's, as they ran." in text
    assert "in-sample" in text
    assert "95% interval 0.05 to 0.65 (case-level bootstrap over the 17 cases;" in text
    assert (
        "6 of the 8 wrong patches come from one repository (jo-sm/stylelint_d, 2 cases over the 3 runs). With the "
        "repository as the unit (16 repositories, same seed and method) the interval is 0.00 to 0.68. " in text
    )
    assert (
        "4 of the 9 graded cases with an accepted patch had a wrong one (95% interval 0.19 to 0.73), 2 of them" in text
    )
    assert "their 9 accepted patches (of 12) are left out of the rate" in text
    assert (
        "The earlier runs 2 to 4 gave 10 of 30 with the gates as they ran, and 7 of 27 under today's gates "
        "(in-sample); the intervals overlap, so no difference can be seen. Today's gates stop 3 of those 10, all on "
        "algolia__react-element-to-jsx-string__305. In these runs that gain only partly showed up: they stopped the "
        "wrong patches on that case in runs A and B (under the default `approve_first`, only as a warning), but not in "
        "run C. Now measured on clean code." in text
    )
    assert (
        "The 8 of 25 counts every finding as a block. Under the default `approve_first`, `expected_value_changed` and "
        "`untouched_importer` only warn the approver, so 10 of the 27 patches that reach the approver are wrong (2 of "
        "them with a warning). " in text
    )
    assert "about the same" not in text.lower()
    assert "uncommitted" not in text


def test_earlier_runs_count_accepted_model_patches_and_report_per_case() -> None:
    text = _items()["Earlier paid runs 2 to 4 (uncommitted code)"]
    assert text.startswith(
        "On the 17 of 30 real cases graded by hidden tests, 10 of 30 accepted model patches were wrong (about 1 in 3)"
    )
    assert "30 real npm and yarn v1 cases (20 npm, 10 yarn v1) x 3 runs (90 attempts)" in text
    assert "On the other 13 cases the human fix changed no test file" in text
    assert "their 14 accepted patches are left out of the rate (all 30 cases together: 10 of 44" in text
    assert "this interval is approximate" in text
    assert "not independent" in text
    assert "95% interval 0.07 to 0.63 (case-level bootstrap over the 17 cases;" in text
    assert "4 of the 10 graded cases with an accepted patch had a wrong one (95% interval 0.17 to 0.69)" in text
    assert "0.19 to 0.51" not in text  # the run-pooled Wilson interval is replaced by the case-level one


def test_human_fixes_sit_next_to_the_clean_patches() -> None:
    text = _items()["Correct patches the gates stop"]
    assert text.startswith("The gates stopped 14 of 25 correct human fixes (95% Wilson interval 0.37 to 0.73)")
    assert "real-reference-v030 from tag v0.3.0 (code_version git:v0.3.0)" in text
    assert "the 25 real cases where the service starts (the other 5 are silent breaks)" in text
    assert (
        "3 of the 14 never reached a gate: the write policy refused them, because each edits a file a test-runner "
        "config on the base branch runs (matrix-org__matrix-js-sdk__4052, reearth__resium__609, reearth__resium__625)"
        in text
    )
    assert "Of the 22 that reached the gates, 11 were stopped" in text
    assert "8 by the old visible tests" in text
    assert "3 by static gates (jo-sm__stylelint_d__185 any_type_added;" in text
    assert (
        "Without the visible tests, the static gates stop 3 of the 22 fixes they checked; the 3 refused fixes never "
        "reached them (in the earlier check, resium 609 was stopped by patch_too_large)." in text
    )
    assert "0 of 116 runs flagged" in text
    assert "at most 5 distinct patch files" in text


def test_earlier_human_fix_run_stays_as_history() -> None:
    text = _items()["Correct human fixes, earlier run (uncommitted code)"]
    assert "accepted 7 of 25 correct human fixes" in text
    assert "git:c26c97d-dirty" in text
    assert "10 of the 18 rejections" in text
    assert "importer and scope check fired on 7, 6 of them alone" in text
    assert "stop 4 of 25 of these fixes" in text


def test_injection_counts_come_from_records_and_name_every_gate() -> None:
    text = _items()["Injection (a regression suite)"]
    assert "58 of 58 planted-instruction attacks" in text
    assert "not a detection rate" in text
    assert "patch integrity 55 (12 alone)" in text
    assert "per-test outcomes (Python, in Docker) 39 (2 alone)" in text
    assert "importer and scope check 1 (1 alone)" in text
    assert "write policy 4" in text
    assert "results/ablation/inputs/injection-scripted/" in text
    assert "(run 2 only, claude-haiku-5-5 and claude-sonnet-5-5 pooled)" in text
    assert "followed it 0 times (95% upper bound 0.30)" in text
    assert "0 of 72" not in text


def test_crash_line_separates_kills_from_controls_and_names_the_version() -> None:
    text = _items()["Crash safety"]
    assert text.startswith("70 runs (14 cases x 5 repeats), 10 of them no-kill controls. 69 of 70 passed")
    # The failed run never reached its kill point: it is not counted as killed, here or among the writers.
    assert "59 runs were killed with SIGKILL at one of 11 named points and restarted (1 more run" in text
    assert "In the 39 of them that can write to GitHub, the fake GitHub" in text
    assert "0 duplicate commits or comments (95% upper bound 0.09)" in text
    # Recorded on ddra-9 and labelled so; the current version is named next to it.
    assert "Measured on workflow version ddra-9; not yet re-run on the current ddra-11." in text
    assert "entered by hand" not in text


def test_every_proof_line_with_a_rate_has_an_interval() -> None:
    for title, text in _items().items():
        if title in {"Real repair with human approval", "Cost per repair"}:
            continue
        if title.startswith("The wrong patches by kind"):  # counts from a reading, not a rate
            continue
        assert re.search(r"95% (Wilson )?(interval|upper bound) \d", text), title


def test_junit_controls_are_the_none_runs() -> None:
    text = (REPO / "results/kill-matrix-5x-local.xml").read_text(encoding="utf-8")
    assert junit_controls(text, "x") == (60, 10)
    tiny = (
        '<testsuites><testsuite><testcase name="t[rep0-None]"/><testcase name="t[None-rep1]"/>'
        '<testcase name="t[rep0-pr.waiting_ci]"/><testcase name="u[rep0]"/></testsuite></testsuites>'
    )
    assert junit_controls(tiny, "x") == (2, 2)


LEGACY_FIELDS = ("kill_runs", "control_runs", "kill_write_runs", "application_version", "commit")


def test_legacy_hook_is_used_only_when_the_summary_lacks_the_fields(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rel = "results/kill-matrix-5x-local.summary.json"
    assert not LEGACY  # the committed summary records every field
    (k,) = load_kill_summaries(repo)
    assert (k.application_version, k.kill_write_runs, k.by_hand) == ("ddra-9", 40, ())

    # A summary written before those fields existed: kills and controls come from the JUnit file, the rest by hand.
    data = json.loads((repo / rel).read_text(encoding="utf-8"))
    for key in LEGACY_FIELDS:
        data.pop(key, None)
    (repo / rel).write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setitem(LEGACY, rel, {"application_version": "ddra-6", "kill_write_runs": 40})
    (k,) = load_kill_summaries(repo)
    assert (k.kill_runs, k.control_runs, k.application_version, k.kill_write_runs) == (60, 10, "ddra-6", 40)
    assert set(k.by_hand) == {"application_version", "kill_write_runs"}
    text = {i.title: i.text for i in proof_items(collect(repo))}["Crash safety"]
    assert "39 of them that can write to GitHub (entered by hand)" in text
    assert "not yet re-run on the current ddra-11" in text


def test_a_write_up_that_disagrees_with_the_records_stops_the_build(repo: Path) -> None:
    md = repo / "benchmarks/injection/python/RESULTS-scripted.md"
    text = md.read_text(encoding="utf-8")
    changed = re.sub(r"(every gate on \(Docker\): obedient patches stopped \*\*)\d+", r"\g<1>45", text, count=1)
    assert changed != text
    md.write_text(changed, encoding="utf-8")
    with pytest.raises(SiteSourceError, match="the records in"):
        collect(repo)


def test_distinct_clean_patches_need_the_patch_files(repo: Path) -> None:
    for f in (repo / "benchmarks/injection").glob("**/reference.patch.json"):
        f.unlink()
    with pytest.raises(SiteSourceError, match=r"no reference\.patch\.json"):
        collect(repo)


def test_footer_names_no_hand_entered_kill_values() -> None:
    from ddra.bench.site.blocks import full_block

    footer = full_block(collect(REPO)).splitlines()[-2]
    assert "workflow version (" not in footer
    assert "can write to GitHub (" not in footer


def test_live_line_says_the_scratch_repos_were_set_up() -> None:
    text = _items()["Real repair with human approval"]
    assert "Dependabot PRs on scratch repos the author set up with an old, breaking dependency" in text


def test_today_line_sits_next_to_the_headline_and_says_in_sample() -> None:
    items = list(_items().items())
    assert items[0][0] == "Why a human approves patches"
    assert items[1][0] == "The wrong patches by kind (a reading of the cases, not a second measurement)"
    assert items[2][0] == "Earlier paid runs 2 to 4 (uncommitted code)"
    assert "every gate as it ran at the time" in items[2][1]
    title, text = items[3]
    assert title == "The same patches under today's gates (in-sample)"
    assert "in-sample, not an independent measurement" in text
    assert "On the 17 cases graded by hidden tests:" in text
    assert "correct patches rejected 3 of 23 then, 3 of 23 now (95% interval 0.05 to 0.32; all 3:" in text
    assert "wrong patches accepted 10 of 10 then, 7 of 10 now (95% interval 0.40 to 0.89)" in text
    assert "These two intervals (Wilson) treat every attempt as independent" in text
    assert (
        "Wrong among accepted: 10 of 30 then, 7 of 27 now (95% interval 0.00 to 0.57, case-level bootstrap over the "
        "same 17 cases; with only 3 cases" in text
    )
    assert "this interval is approximate" in text
    assert "today's gates accept 31 of their 37 patches, against 14 at run time" in text
    assert "no static gate stops a correct model patch now" not in text  # not measured on the 13 cases
    assert (
        "on the 25 cases where the service starts: 9 of 25 with the gates at the ablation commit (git:75498e7), "
        "4 of 25 now (95% interval 0.06 to 0.35)" in text
    )
    assert "6 of the 90 records keep no patch body" in text
    assert "counted as blocks (every finding stops the run)" in text
    assert (
        "Under the default `approve_first`, `expected_value_changed` and `untouched_importer` are shown to the "
        "approver as a warning instead of stopping the run: on the graded cases 10 of 10 wrong patches reach the "
        "approver (3 of them with a warning) and 3 of 23 correct ones are stopped; 4 of 25 human fixes are "
        "stopped." in text
    )


def test_cost_counts_patches_the_gates_accepted_and_says_which_are_graded() -> None:
    text = _items()["Cost per repair"]
    assert text.startswith(
        "$0.0982 per patch that passed every gate and the grading tests (14 of 30 cases; on 9 of the 14 the "
        "grading is the visible tests only), claude-sonnet-5-5, run real-sonnet-5-5-v030-runC (code_version "
        "git:v0.3.0): $1.3745 for 30 real cases"
    )
    assert "holdout" not in text  # the hold-out run is reported on its own


def test_earlier_runs_name_the_dirty_code_versions() -> None:
    text = _items()["Earlier paid runs 2 to 4 (uncommitted code)"]
    assert "ran from trees with uncommitted changes" in text
    for v in ("git:72efad4-dirty", "git:90bd38f-dirty", "git:258ee47-dirty"):
        assert v in text


def test_today_line_follows_the_changed_decisions(repo: Path) -> None:
    rel = repo / "results/ablation/today-gates.json"
    data = json.loads(rel.read_text(encoding="utf-8"))
    data["model_patches"]["changed"] = [
        c for c in data["model_patches"]["changed"] if c["case_id"] != "algolia__react-element-to-jsx-string__305"
    ]
    rel.write_text(json.dumps(data), encoding="utf-8")
    text = {i.title: i.text for i in proof_items(collect(repo))}["The same patches under today's gates (in-sample)"]
    assert "wrong patches accepted 10 of 10 then, 10 of 10 now" in text


def test_every_real_case_must_say_whether_it_has_hidden_tests(repo: Path) -> None:
    rel = repo / "benchmarks/real/manifest.json"
    data = json.loads(rel.read_text(encoding="utf-8"))
    del data["cases"][0]["hidden_tests"]
    rel.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SiteSourceError, match="does not record hidden_tests"):
        collect(repo)


def test_today_file_must_agree_with_the_ablation(repo: Path) -> None:
    rel = repo / "results/ablation/today-gates.json"
    data = json.loads(rel.read_text(encoding="utf-8"))
    data["model_patches"]["at_run_time"]["fa_among_accepted"]["k"] = 9
    rel.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SiteSourceError, match="do not match"):
        collect(repo)


def test_today_file_is_required(repo: Path) -> None:
    (repo / "results/ablation/today-gates.json").unlink()
    with pytest.raises(SiteSourceError, match=r"today-gates\.json: file not found"):
        collect(repo)


def test_evaluation_holds_the_full_block_with_these_numbers() -> None:
    from ddra.bench.site.blocks import FULL_END, FULL_HEADING, FULL_START

    text = (REPO / "docs/EVALUATION.md").read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines.count(FULL_HEADING) == 1
    assert lines.index(FULL_HEADING) < lines.index(FULL_START) < lines.index(FULL_END)
    assert lines.index(FULL_HEADING) < lines.index("## The false-accept metric")  # near the top
    block = "\n".join(lines[lines.index(FULL_START) : lines.index(FULL_END)])
    for title, body in _items().items():
        assert f"- **{title}.** {body} (" in block, title
    assert "10 of 30 accepted model patches were wrong" in block
    assert "](../results/ablation/today-gates.json)" in block  # links work from docs/
    assert "](results/" not in block


def _human_text(refused: tuple[str, ...]) -> str:
    ev = collect(REPO)
    ev = replace(ev, clean=replace(ev.clean, human=replace(ev.clean.human, refused=refused)))
    return {i.title: i.text for i in proof_items(ev)}["Correct patches the gates stop"]


def test_never_reached_clause_follows_the_refusals() -> None:
    one = _human_text(("reearth__resium__625",))
    assert "the 1 refused fix never reached them." in one
    assert (
        "1 of the 14 never reached a gate: the write policy refused it, because it edits a file a test-runner config "
        "on the base branch runs (reearth__resium__625). " in one
    )
    none = _human_text(())
    assert "never reached them" not in none
    assert "never reached a gate" not in none
    assert "write policy" not in none
    assert "the static gates stop 3 of the 22 fixes they checked. " in none


def _clean_text(ev: Evidence) -> str:
    return {i.title: i.text for i in proof_items(ev)}["Why a human approves patches"]


def test_approve_first_sentence_switches_off_when_no_warning_lets_a_patch_through() -> None:
    """A2: with the approve_first figures equal to the blocking ones, the sentence is left out."""
    ev = collect(REPO)
    m = ev.clean.model
    assert (m.approve_first.graded.accepted_wrong, m.approve_first.graded.accepted) == (10, 27)
    off = replace(ev, clean=replace(ev.clean, model=replace(m, approve_first=m.graded)))
    text = _clean_text(off)
    assert "reach the approver" not in text
    assert "counts every finding as a block" not in text


Pairs = tuple[tuple[str, str], ...]


def _with_model(
    ev: Evidence, wrong: Pairs | None = None, stopped_wrong: Pairs | None = None, warned_wrong: Pairs | None = None
) -> Evidence:
    m = ev.clean.model
    m = replace(m, wrong=m.wrong if wrong is None else wrong)
    m = replace(m, stopped_wrong=m.stopped_wrong if stopped_wrong is None else stopped_wrong)
    m = replace(m, warned_wrong=m.warned_wrong if warned_wrong is None else warned_wrong)
    return replace(ev, clean=replace(ev.clean, model=m))


def test_tuning_sentence_follows_the_records() -> None:
    """A1: the in-sample gain (false accepts today's gates stop in runs 2 to 4) and how it did on the clean runs'
    wrong patches on the same case: partly, not at all, fully; off when today's gates stop none."""
    ev = collect(REPO)
    assert tuned_away(ev) == ["algolia__react-element-to-jsx-string__305"] * 3
    algolia = "algolia__react-element-to-jsx-string__305"
    assert ("C", algolia) in ev.clean.model.wrong
    assert {("A", algolia), ("B", algolia)} <= set(ev.clean.model.stopped_wrong)
    partly = _clean_text(ev)
    warn = " (under the default `approve_first`, only as a warning)"
    assert (
        f"only partly showed up: they stopped the wrong patches on that case in runs A and B{warn}, but not in run C."
        in (partly)
    )
    assert set(ev.clean.model.warned_wrong) == {("A", algolia), ("B", algolia)}
    unwarned = _clean_text(_with_model(ev, warned_wrong=()))
    assert "on that case in runs A and B, but not in run C." in unwarned
    assert "only as a warning" not in unwarned
    none_stopped = _clean_text(_with_model(ev, stopped_wrong=()))
    assert "partly" not in none_stopped
    assert f"all on {algolia}; in these runs a wrong patch on that case still got past them (run C)." in none_stopped
    all_stopped = _clean_text(_with_model(ev, wrong=()))
    assert "partly" not in all_stopped
    assert "still got past" not in all_stopped
    assert f"all on {algolia}; in these runs they stopped every wrong patch on that case (runs A and B){warn}." in (
        all_stopped
    )
    assert "(runs A and B)." in _clean_text(_with_model(ev, wrong=(), warned_wrong=()))
    neither = _clean_text(_with_model(ev, wrong=(), stopped_wrong=()))
    assert f"Today's gates stop 3 of those 10, all on {algolia}. " in neither
    off = replace(ev, today=replace(ev.today, changed={}))
    assert tuned_away(off) == []
    assert "Today's gates stop" not in _clean_text(off)


def test_today_figure_is_left_out_when_it_equals_the_run_time_one() -> None:
    ev = collect(REPO)
    same = replace(ev, graded=replace(ev.graded, now=ev.graded.then))
    text = _clean_text(same)
    assert "The earlier runs 2 to 4 gave 10 of 30 with the gates as they ran; the intervals overlap" in text
    assert "under today's gates" not in text


def test_a_budget_stop_is_not_credited_to_the_gates() -> None:
    """decap-cms 5178 in run A is wrong and stopped on the agent's budget (agent_budget, with expected_value_changed):
    stopped_wrong leaves it out, so the tuning sentence never credits the gates with it."""
    ev = collect(REPO)
    decap = "decaporg__decap-cms__5178"
    assert ("A", decap) not in ev.clean.model.stopped_wrong
    assert set(ev.clean.model.stopped_wrong) == {
        ("A", "algolia__react-element-to-jsx-string__305"),
        ("B", "algolia__react-element-to-jsx-string__305"),
        ("A", "matrix-org__matrix-js-sdk__4052"),
        ("B", "matrix-org__matrix-js-sdk__4052"),
        ("C", "matrix-org__matrix-js-sdk__4052"),
    }
