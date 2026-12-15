"""The Proof block's numbers, pinned to the committed files, and the checks that keep them honest."""

import json
import re
from pathlib import Path

import pytest

from ddra.bench.site.evidence import collect
from ddra.bench.site.kills import LEGACY, junit_controls, load_kill_summaries
from ddra.bench.site.proof import proof_items
from ddra.bench.site.sources import SiteSourceError

from .conftest import REPO


def _items() -> dict[str, str]:
    return {i.title: i.text for i in proof_items(collect(REPO))}


def test_headline_counts_accepted_model_patches_and_reports_per_case() -> None:
    text = _items()["Why a human approves patches"]
    assert text.startswith("10 of 44 accepted model patches were wrong (about 1 in 4)")
    assert "30 real npm and yarn v1 cases (20 npm, 10 yarn v1) x 3 runs (90 attempts)" in text
    assert "this interval is approximate" in text
    assert "not independent" in text
    assert "95% interval 0.03 to 0.45 (case-level bootstrap;" in text
    assert "4 of the 15 cases with an accepted patch had a wrong one" in text
    assert "0.13 to 0.37" not in text  # the run-pooled Wilson interval is replaced by the case-level one


def test_human_fixes_sit_next_to_the_clean_patches() -> None:
    text = _items()["Correct patches the gates stop"]
    assert "accepted 7 of 25 correct human fixes" in text
    assert "git:c26c97d-dirty" in text
    assert "10 of the 18 rejections" in text
    assert "importer and scope check fired on 7, 6 of them alone" in text
    assert "0 of 116 runs flagged" in text
    assert "at most 5 distinct patch files" in text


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
    assert text.startswith("65 runs (13 cases x 5 repeats) = 55 killed with SIGKILL at one of 11 named points")
    assert "+ 10 no-kill controls" in text
    assert "40 killed runs that can write to GitHub (entered by hand)" in text
    assert "0 duplicate commits or comments (95% upper bound 0.09)" in text
    assert "workflow version ddra-6" in text
    assert "not yet re-run on the current ddra-8" in text


def test_every_proof_line_with_a_rate_has_an_interval() -> None:
    for title, text in _items().items():
        if title in {"Real repair with human approval", "Cost per repair"}:
            continue
        assert re.search(r"95% (interval|upper bound) \d", text), title


def test_junit_controls_are_the_none_runs() -> None:
    text = (REPO / "results/kill-matrix-5x-local.xml").read_text(encoding="utf-8")
    assert junit_controls(text, "x") == (55, 10)
    tiny = (
        '<testsuites><testsuite><testcase name="t[rep0-None]"/><testcase name="t[None-rep1]"/>'
        '<testcase name="t[rep0-pr.waiting_ci]"/><testcase name="u[rep0]"/></testsuite></testsuites>'
    )
    assert junit_controls(tiny, "x") == (2, 2)


def test_legacy_hook_is_used_only_when_the_summary_lacks_the_fields(repo: Path) -> None:
    rel = "results/kill-matrix-5x-local.summary.json"
    assert rel in LEGACY
    (k,) = load_kill_summaries(repo)
    assert (k.application_version, k.kill_write_runs) == ("ddra-6", 40)
    assert set(k.by_hand) == {"application_version", "kill_write_runs"}
    # The hand value agrees with what the committed files say: 45 write runs minus the 5 no-kill PR runs.
    junit = (repo / "results/kill-matrix-5x-local.xml").read_text(encoding="utf-8")
    pr_controls = len(re.findall(r'name="test_pr_run_survives_kill\[[^"]*None[^"]*\]"', junit))
    assert k.github_write_tests is not None
    assert k.github_write_tests - pr_controls == 40

    data = json.loads((repo / rel).read_text(encoding="utf-8"))
    data |= {"kill_runs": 3, "control_runs": 1, "kill_write_runs": 2, "application_version": "ddra-8", "commit": "x"}
    (repo / rel).write_text(json.dumps(data), encoding="utf-8")
    (k,) = load_kill_summaries(repo)
    assert (k.kill_runs, k.control_runs, k.kill_write_runs, k.application_version, k.commit, k.by_hand) == (
        3,
        1,
        2,
        "ddra-8",
        "x",
        (),
    )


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


def test_footer_lists_every_hand_entered_value() -> None:
    from ddra.bench.site.proof import readme_block

    footer = readme_block(collect(REPO)).splitlines()[-2]
    assert "entered by hand" in footer
    assert "workflow version (ddra-6)" in footer
    assert "can write to GitHub (40)" in footer


def test_live_line_says_the_scratch_repos_were_set_up() -> None:
    text = _items()["Real repair with human approval"]
    assert "Dependabot PRs on scratch repos the author set up with an old, breaking dependency" in text


def test_today_line_sits_next_to_the_headline_and_says_in_sample() -> None:
    items = list(_items().items())
    assert items[0][0] == "Why a human approves patches"
    assert "every gate as it ran at the time" in items[0][1]
    title, text = items[1]
    assert title == "The same patches under today's gates (in-sample)"
    assert "in-sample, not an independent measurement" in text
    assert "correct patches rejected 24 of 58 then, 7 of 58 now (95% interval 0.06 to 0.23; all 7:" in text
    assert "no static gate stops a correct model patch now" in text
    assert "wrong patches accepted 10 of 12 then, 7 of 12 now (95% interval 0.32 to 0.81)" in text
    assert "These two intervals (Wilson) treat every attempt as independent" in text
    assert "Wrong among accepted: 7 of 58 (95% interval 0.00 to 0.27, case-level bootstrap; with only 3 cases" in text
    assert "this interval is approximate" in text
    assert (
        "10 of 30 with the gates at the ablation commit (git:75498e7), 4 of 30 now (95% interval 0.05 to 0.30)" in text
    )
    assert "6 of the 90 records keep no patch body" in text


def test_headline_names_the_dirty_code_versions() -> None:
    text = _items()["Why a human approves patches"]
    assert "ran from trees with uncommitted changes" in text
    for v in ("git:72efad4-dirty", "git:90bd38f-dirty", "git:258ee47-dirty"):
        assert v in text


def test_today_line_counts_static_gate_rejections(repo: Path) -> None:
    rel = repo / "results/ablation/today-gates.json"
    data = json.loads(rel.read_text(encoding="utf-8"))
    data["model_patches"]["today"]["correct_rejected_why"] = {"static_gate": 2, "tests": 0, "agent_did_not_finish": 5}
    rel.write_text(json.dumps(data), encoding="utf-8")
    text = {i.title: i.text for i in proof_items(collect(repo))}["The same patches under today's gates (in-sample)"]
    assert "0.23; 2 of 7 stopped by a static gate)" in text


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
