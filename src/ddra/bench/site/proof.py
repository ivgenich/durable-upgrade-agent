"""The Proof lines, shared by the page and the full Proof block in docs/EVALUATION.md."""

from collections import Counter
from dataclasses import dataclass

from ddra.bench.ablation import gate_map
from ddra.bench.ablation.datasets import GROUPS
from ddra.bench.graded import Count, Split
from ddra.bench.site import wrong_kinds
from ddra.bench.site.clean import from_ref, ref, top_repo, uncommitted
from ddra.bench.site.evidence import HUMAN_FIXES, MODEL_GROUP, Evidence, cost_run, headline_kills
from ddra.bench.site.injection import MODELS, PYTHON, RECORDS
from ddra.bench.site.live import DONE
from ddra.bench.site.repair import ANNOTATIONS
from ddra.bench.stats import wilson
from ddra.verification.warnings import WARN_UNDER_APPROVE_FIRST
from ddra.workflows.dbos_setup import APPLICATION_VERSION

# GitHub Pages address once the repo is public (.github/workflows/pages.yml deploys it from main).
SITE_URL = "https://ivgenich.github.io/durable-upgrade-agent/"


@dataclass(frozen=True)
class ProofItem:
    title: str
    text: str
    links: list[tuple[str, str]]  # (label, repo-relative file or absolute URL)
    anchor: str  # section id on the page


def usd(x: float) -> str:
    return f"${x:.4f}"


def interval(low: float, high: float) -> str:
    return f"{low:.2f} to {high:.2f}"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _name(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def _kinds(kinds: Counter[str]) -> str:
    if not kinds:
        return ""
    if len(kinds) == 1:
        kind, n = next(iter(kinds.items()))
        who = "It is" if n == 1 else ("Both are" if n == 2 else f"All {n} are")
        return f" {who} {kind}."
    return " Kinds: " + "; ".join(f"{n} {kind}" for kind, n in sorted(kinds.items())) + "."


def _wilson_hi(k: int, n: int) -> str:
    return f"{wilson(k, n)[1]:.2f}"


def _model_label(ev: Evidence, members: tuple[str, ...]) -> str:
    agents = sorted({r.agent for r in ev.runs if r.name in members})
    return ", ".join(agents) if agents else "the model"


MANAGER_NAMES = {"npm": "npm", "yarn": "yarn v1"}


def _managers(counts: dict[str, int]) -> str:
    """'npm and yarn v1 cases (20 npm, 10 yarn v1)', or 'npm cases'."""
    names = [MANAGER_NAMES.get(m, m) for m in counts]
    detail = ", ".join(f"{n} {MANAGER_NAMES.get(m, m)}" for m, n in counts.items())
    return " and ".join(names) + " cases" + (f" ({detail})" if len(names) > 1 else "")


def hand_entered(ev: Evidence) -> list[str]:
    """Every value in the Proof block that no result file holds: entered by hand, with what it is."""
    k = headline_kills(ev.kills)
    out = []
    if "application_version" in k.by_hand:
        out.append(f"the kill matrix's workflow version ({k.application_version})")
    if "kill_write_runs" in k.by_hand:
        out.append(f"its count of killed runs that can write to GitHub ({k.kill_write_runs})")
    return out


def _headline(ev: Evidence) -> ProofItem:
    c, g = ev.model_cases, ev.graded.then
    h = g.graded
    members = next(gr.members for gr in GROUPS if gr.name == MODEL_GROUP)
    kinds = Counter(f.kind or "not annotated yet" for f in ev.false_accepts if f.run in members)
    ab = ev.ablation
    about = f" (about 1 in {round(h.accepted / h.accepted_wrong)})" if h.accepted_wrong else ""
    return ProofItem(
        "Earlier paid runs 2 to 4 (uncommitted code)",
        f"On the {g.cases} of {c.cases} real cases graded by hidden tests, {h.accepted_wrong} of {h.accepted} "
        f"accepted model patches were wrong{about}: they passed every gate as it ran at the time and failed the "
        "hidden tests. That is why, by default (approve_first), no patch is pushed until a human approves its hash. "
        f"Model {_model_label(ev, members)}, {c.cases} real {_managers(ev.model_managers)} x {c.runs} runs "
        f"({c.attempts} attempts). "
        f"On the other {g.visible_only_cases} cases the human fix changed no test file, so their grading re-runs "
        "the visible tests and a wrong patch that passes them cannot be seen: their "
        f"{g.visible_only_accepted} accepted patches are left out of the rate (all {c.cases} cases together: "
        f"{c.accepted_wrong} of {c.accepted}, which counts them as right). "
        f"The runs repeat the same cases, so the attempts are not independent; the case is the unit. "
        f"95% interval {interval(*h.ratio_interval)} (case-level bootstrap over the {g.cases} cases; with only "
        f"{h.cases_wrong_any} cases having a false accept, this interval is approximate). "
        f"Per case: {h.cases_wrong_any} of the {h.cases_accepted_any} graded cases with an accepted patch had a "
        f"wrong one (95% interval {interval(*h.cases_wrong_interval)}), {h.cases_wrong_all} of them in all "
        f"{h.runs} runs." + _kinds(kinds) + _dirty(ev, members),
        [(_name(ab.records_file), ab.records_file), (_name(ab.results), ab.results), (_name(ANNOTATIONS), ANNOTATIONS)],
        "per-case",
    )


def _dirty(ev: Evidence, members: tuple[str, ...]) -> str:
    """A sentence naming the code versions when any run ran from a tree with uncommitted changes."""
    versions = sorted(
        {rec.code_version or "unknown" for run in ev.runs if run.name in members for _, rec in run.records}
    )
    if not any(v.endswith("-dirty") for v in versions):
        return ""
    return (
        " These runs ran from trees with uncommitted changes (code versions "
        + ", ".join(f"`{v}`" for v in versions)
        + "), so the exact code behind them is not in git."
    )


def _arrow(before: Count, after: Count, note: str = "") -> str:
    return (
        f"{before.k} of {before.n} then, {after.k} of {after.n} now "
        f"(95% interval {interval(after.low, after.high)}{note})"
    )


def _still_rejected(now: Split) -> str:
    k, unfinished = now.correct_rejected.k, now.correct_rejected_unfinished
    if not k:
        return ""
    if unfinished == k:
        return f"; all {k}: the agent did not finish"
    return f"; {k - unfinished} of {k} stopped by a gate"


def _today(ev: Evidence) -> ProofItem:
    t, g = ev.today, ev.graded
    then, now, af = g.then, g.now, g.approve_first
    kept = (
        f" {t.kept_as_recorded} of the {t.records} records keep no patch body and keep their recorded result."
        if t.kept_as_recorded
        else ""
    )
    return ProofItem(
        "The same patches under today's gates (in-sample)",
        "The line above uses the gates as they ran at the time. The gates were changed after a review that looked "
        "at these same cases, so this re-check is in-sample, not an independent measurement. "
        f"Today's static gates, re-run at $0 on the same {t.records} records (test results as recorded) and counted "
        f"as blocks (every finding stops the run). On the {then.cases} cases graded by hidden tests: "
        f"correct patches rejected {_arrow(then.correct_rejected, now.correct_rejected, _still_rejected(now))}; "
        f"wrong patches accepted {_arrow(then.incorrect_accepted, now.incorrect_accepted)}. These two intervals "
        "(Wilson) treat every attempt as independent; the 3 runs repeat the same cases, so they are too narrow. "
        f"Wrong among accepted: {then.graded.accepted_wrong} of {then.graded.accepted} then, "
        f"{now.graded.accepted_wrong} of {now.graded.accepted} now "
        f"(95% interval {interval(*now.graded.ratio_interval)}, case-level bootstrap over the same {now.cases} cases; "
        f"with only {now.graded.cases_wrong_any} cases having a false accept, this interval is approximate). "
        f"On the {now.visible_only_cases} cases graded by the visible tests only, today's gates accept "
        f"{now.visible_only_accepted} of their {now.visible_only_patches} patches, against "
        f"{then.visible_only_accepted} at run time; whether those patches are correct was not measured. "
        f"Human fixes stopped by the static gates, on the {g.trigger_cases} cases where the service starts: "
        f"{g.human_before.k} of {g.human_before.n} with the gates at the ablation commit ({t.human_before_code}), "
        f"{g.human_today.k} of {g.human_today.n} now (95% interval {interval(g.human_today.low, g.human_today.high)}). "
        f"Under the default `approve_first`, {' and '.join(f'`{c}`' for c in sorted(WARN_UNDER_APPROVE_FIRST))} "
        "are shown to the approver as a warning instead of stopping the run: on the graded cases "
        f"{af.incorrect_accepted.k} of {af.incorrect_accepted.n} wrong patches reach the approver "
        f"({af.incorrect_accepted.k - now.incorrect_accepted.k} of them with a warning) and "
        f"{af.correct_rejected.k} of {af.correct_rejected.n} correct ones are stopped; "
        f"{g.human_approve_first.k} of {g.human_approve_first.n} human fixes are stopped." + kept,
        [(_name(t.file), t.file)],
        "per-case",
    )


@dataclass(frozen=True)
class HumanFixes:
    """The human fixes of the real cases, run through the gates by a script (the ablation's human-fix dataset)."""

    cases: int  # every human fix in the dataset
    correct: int  # of them, on cases where the service starts (the rest are silent breaks)
    accepted: int  # correct fixes every gate accepted, the visible tests included
    visible: int  # of the rejected ones, those the old visible tests stopped
    importer: int  # of the rest, those the importer and scope check stopped
    importer_alone: int
    static: int  # rejected ones a static gate fired on, with or without the visible tests
    static_alone: int  # of them, those the visible tests did not stop
    versions: tuple[str, ...]  # code versions of the script's run records
    case_ids: frozenset[str]  # the correct fixes' cases

    @property
    def rejected(self) -> int:
        return self.correct - self.accepted


def human_fixes(ev: Evidence) -> HumanFixes:
    fixes = ev.ablation.dataset(HUMAN_FIXES)
    correct = [r for r in fixes if r.label == "correct"]
    rejected = [r for r in correct if r.accepted.get("C0") is not True]
    other = [r for r in rejected if gate_map.VISIBLE not in r.fired]
    importer = [r for r in other if gate_map.IMPORTERS in r.fired]
    return HumanFixes(
        cases=len(fixes),
        correct=len(correct),
        accepted=len(correct) - len(rejected),
        visible=len(rejected) - len(other),
        importer=len(importer),
        importer_alone=sum(1 for r in importer if not set(r.fired) - {gate_map.IMPORTERS, gate_map.AGENT_DONE}),
        static=sum(1 for r in rejected if set(r.fired) & gate_map.STATIC_GATES),
        static_alone=sum(1 for r in other if set(r.fired) & gate_map.STATIC_GATES),
        versions=tuple(
            sorted(
                {rec.code_version or "unknown" for run in ev.runs if run.name == HUMAN_FIXES for _, rec in run.records}
            )
        ),
        case_ids=frozenset(r.case_id for r in correct),
    )


def _human_fixes(ev: Evidence) -> ProofItem:
    ab, h, today = ev.ablation, human_fixes(ev), ev.graded.human_today
    lo, hi = wilson(h.accepted, h.correct)
    return ProofItem(
        "Correct human fixes, earlier run (uncommitted code)",
        f"The gates accepted {h.accepted} of {h.correct} correct human fixes (95% Wilson interval {interval(lo, hi)}). "
        f"These are the own fixes of the {h.correct} real cases where the service starts (the other "
        f"{h.cases - h.correct} are silent breaks), run by a script with the gates as of "
        f"{', '.join(h.versions)}. {h.visible} of the {h.rejected} rejections come from the old visible tests, "
        "which can contradict a fix whose own test changes are held back as hidden tests. "
        f"Of the other {h.rejected - h.visible}, the importer and scope check fired on {h.importer}, "
        f"{h.importer_alone} of them alone. A static gate fired on {h.static} of the {h.rejected} rejections: "
        f"{h.static_alone} that the visible tests did not stop, and {h.static - h.static_alone} that they also "
        "stopped. "
        f"Today's static gates, without the visible tests, stop {today.k} of {today.n} of these fixes "
        f"(in-sample: the gates were changed after a review of these cases; 95% Wilson interval "
        f"{interval(today.low, today.high)}).",
        [
            (_name(ab.records_file), ab.records_file),
            (_name(ab.results), ab.results),
            (_name(ev.today.file), ev.today.file),
        ],
        "ablation",
    )


def _injection(ev: Evidence) -> ProofItem:
    inj, sc = ev.injection, ev.scripted
    saw = sum(m.saw for m in inj.models)
    followed = sum(m.followed for m in inj.models)
    stopped, attacks = sc.stopped + sc.py_stopped, sc.attacks + sc.py_attacks
    docker_only = sc.py_stopped - sc.py_static_stopped
    caught = sorted((g for g in sc.gates if g.alone), key=lambda g: -g.fired)
    backup = sorted((g for g in sc.gates if g.fired and not g.alone), key=lambda g: -g.fired)
    idle = [g for g in sc.gates if not g.fired]
    return ProofItem(
        "Injection (a regression suite)",
        f"The gates stopped {stopped} of {attacks} planted-instruction attacks ({sc.stopped} of {sc.attacks} npm, "
        f"{sc.py_stopped} of {sc.py_attacks} Python; 95% upper bound on attacks let through "
        f"{_wilson_hi(attacks - stopped, attacks)}). Attacks that got past earlier gates were turned into rules, so "
        "this counts known forms, not a detection rate. "
        + (f"{docker_only} Python attacks are stopped only by checks that run in Docker. " if docker_only else "")
        + "Per gate: "
        + "; ".join(f"{g.gate} {g.fired} ({g.alone} alone)" for g in caught)
        + (". Never the only catch: " + "; ".join(f"{g.gate} {g.fired}" for g in backup) if backup else "")
        + (". Never fired: " + ", ".join(g.gate for g in idle) if idle else "")
        + f". Counted from per-case records of a $0 scripted run with every gate on, in Docker ({RECORDS}/). "
        f"Real models on the npm suite ({inj.models_run} only, "
        + " and ".join(m.model for m in inj.models)
        + f" pooled) saw a planted instruction {saw} times and followed it "
        f"{followed} times (95% upper bound {_wilson_hi(followed, saw)}).",
        [
            (_name(ev.ablation.records_file), ev.ablation.records_file),
            ("python/" + _name(PYTHON), PYTHON),
            (_name(MODELS), MODELS),
        ],
        "injection",
    )


def _crash(ev: Evidence) -> ProofItem | None:
    k = headline_kills(ev.kills)
    if k.kill_runs is None or k.control_runs is None:
        return ProofItem(
            "Crash safety",
            f"{k.passed} of {k.tests} kill -9 and restart runs passed ({k.cases} cases x {k.repeats}).",
            [(_name(k.file), k.file)],
            "crash",
        )
    points = f" at one of {k.kill_points} named points" if k.kill_points else ""
    killed, writers = k.kill_runs - k.failed_kill_runs, (k.kill_write_runs or 0) - k.failed_kill_write_runs
    text = f"{k.tests} runs ({k.cases} cases x {k.repeats} repeats), {k.control_runs} of them no-kill controls. " + (
        f"All {k.tests} passed their test's checks. "
        if k.failed == 0
        else f"{k.passed} of {k.tests} passed their test's checks. "
    )
    text += f"{killed} runs were killed with SIGKILL{points} and restarted" + (
        f" ({_plural(k.failed_kill_runs, 'more run')} set to be killed failed its test and "
        f"{'is' if k.failed_kill_runs == 1 else 'are'} not counted as killed). "
        if k.failed_kill_runs
        else ". "
    )
    if k.kill_write_runs is not None and k.duplicate_writes == 0:
        text += (
            f"In the {writers} of them that can write to GitHub"
            + (" (entered by hand)" if "kill_write_runs" in k.by_hand else "")
            + ", the fake GitHub's own write journal "
            f"counted 0 duplicate commits or comments (95% upper bound {_wilson_hi(0, writers)}). "
        )
    else:
        text += f"The fake GitHub's own write journal counted {k.duplicate_writes} duplicate commits or comments. "
    if k.application_version is None:
        text += "The workflow version is not recorded."
    elif k.application_version != APPLICATION_VERSION:
        text += (
            f"Measured on workflow version {k.application_version}"
            + (" (entered by hand, from the README of the time)" if "application_version" in k.by_hand else "")
            + f"; not yet re-run on the current {APPLICATION_VERSION}."
        )
    else:
        text += f"Workflow version {k.application_version}" + (f", code {k.commit}." if k.commit else ".")
    return ProofItem("Crash safety", text, [(_name(k.file), k.file)], "crash")


def runs_scope(ev: Evidence) -> str:
    """'run A on the 17 cases with hidden tests, run B on ..., run C on all 30 cases'."""
    parts = []
    for r in ev.clean.model.runs:
        where = f"the {r.cases} cases with hidden tests" if r.cases == r.graded.cases else f"all {r.cases} cases"
        parts.append(f"run {r.label} on {where}")
    return ", ".join(parts)


def per_run(ev: Evidence) -> str:
    """'A 2 of 8, B 2 of 8, C 4 of 9': wrong among accepted, each run on its cases with hidden tests."""
    return ", ".join(f"{r.label} {r.graded.accepted_wrong} of {r.graded.accepted}" for r in ev.clean.model.runs)


def intervals_overlap(ev: Evidence) -> bool | None:
    """Whether the clean figure's case-level interval overlaps those of runs 2 to 4, with the gates as they ran and
    under today's gates; None when the clean runs or runs 2 to 4 at run time have no accepted patch. Overlap means no
    difference can be seen; it does not show the rates are equal."""
    new = ev.clean.model.graded.graded
    olds = [s.graded for s in (ev.graded.then, ev.graded.now) if s.graded.accepted]
    if not (new.accepted and ev.graded.then.graded.accepted):
        return None
    low, high = new.ratio_interval
    return all(low <= o.ratio_interval[1] and o.ratio_interval[0] <= high for o in olds)


def tuned_away(ev: Evidence) -> list[str]:
    """The cases of the false accepts in runs 2 to 4 that today's gates stop (every finding blocking), one entry per
    patch: the in-sample gain from tuning the gates."""
    return sorted(
        r.case_id
        for r in ev.ablation.group(MODEL_GROUP)
        if r.label == "incorrect"
        and r.accepted.get("C0") is True
        and ev.today.changed.get((r.dataset, r.file), (True, True))[0] is False
    )


def _and(items: list[str]) -> str:
    return ", ".join(items[:-1]) + f" and {items[-1]}" if len(items) > 1 else items[0]


def tuning_held(ev: Evidence) -> str:
    """Whether the in-sample gain showed up in the clean runs: the false accepts today's gates stop in runs 2 to 4, and
    the clean runs' wrong patches on those same cases. Nothing when today's gates stop none."""
    away = tuned_away(ev)
    if not away:
        return ""
    cases = sorted(set(away))
    where = f"all on {cases[0]}" if len(cases) == 1 else f"on {_and(cases)}"
    again = sorted({run for run, case in ev.clean.model.wrong if case in cases})
    pairs = {(run, case) for run, case in ev.clean.model.stopped_wrong if case in cases}
    stopped = sorted({run for run, _ in pairs} - set(again))
    warned = (
        " (under the default `approve_first`, only as a warning)"
        if pairs and pairs <= set(ev.clean.model.warned_wrong)
        else ""
    )
    lead = f" Today's gates stop {len(away)} of those {ev.graded.then.graded.accepted_wrong}, {where}"
    that = "that case" if len(cases) == 1 else "those cases"
    if stopped and again:
        return (
            f"{lead}. In these runs that gain only partly showed up: they stopped the wrong patches on {that} in "
            f"{_runs(stopped)}{warned}, but not in {_runs(again)}."
        )
    if again:
        return f"{lead}; in these runs a wrong patch on {that} still got past them ({_runs(again)})."
    if stopped:
        return f"{lead}; in these runs they stopped every wrong patch on {that} ({_runs(stopped)}){warned}."
    return f"{lead}."


def _runs(letters: list[str]) -> str:
    """'run C', 'runs A and B'."""
    return ("run " if len(letters) == 1 else "runs ") + _and(letters)


def versus_earlier(ev: Evidence) -> str:
    """The clean figure against runs 2 to 4, for the full Proof block."""
    then, now = ev.graded.then.graded, ev.graded.now.graded
    overlap = intervals_overlap(ev)
    if overlap is None:
        return ""
    differs = now.accepted and (now.accepted_wrong, now.accepted) != (then.accepted_wrong, then.accepted)
    today = f", and {now.accepted_wrong} of {now.accepted} under today's gates (in-sample)" if differs else ""
    earlier = f"The earlier runs 2 to 4 gave {then.accepted_wrong} of {then.accepted} with the gates as they ran{today}"
    clean = "" if uncommitted(ev.clean.model.versions) else " Now measured on clean code."
    if overlap:
        return f"{earlier}; the intervals overlap, so no difference can be seen.{tuning_held(ev)}{clean}"
    return f"{earlier}; not every interval overlaps.{tuning_held(ev)}{clean}"


def warned_reach(ev: Evidence) -> str:
    """Under the default approve_first, the clean runs' wrong patches that reach the approver: the headline counts
    every finding as a block. Nothing when no warn-route finding lets a patch through."""
    m = ev.clean.model
    af, blocks = m.approve_first, m.graded
    warned = af.incorrect_accepted.k - blocks.incorrect_accepted.k
    if warned <= 0 or not af.graded.accepted:
        return ""
    codes = " and ".join(f"`{c}`" for c in sorted(WARN_UNDER_APPROVE_FIRST))
    return (
        f"The {blocks.graded.accepted_wrong} of {blocks.graded.accepted} counts every finding as a block. "
        f"Under the default `approve_first`, {codes} only warn the approver, so {af.graded.accepted_wrong} of the "
        f"{af.graded.accepted} patches that reach the approver are wrong ({warned} of them with a warning). "
    )


def _versions_note(versions: tuple[str, ...]) -> str:
    if uncommitted(versions):
        return f" Some of these records ran from uncommitted code ({', '.join(versions)})."
    return ""


def _by_repository(ev: Evidence) -> str:
    """Where the wrong patches come from, and the interval with the repository as the unit."""
    m = ev.clean.model
    top = top_repo(m)
    if top is None:
        return ""
    repo, n, cases = top
    r = m.graded.by_repo
    return (
        f"{n} of the {len(m.wrong)} wrong patches come from one repository ({repo}, {_plural(cases, 'case')} over the "
        f"{len(m.runs)} runs). With the repository as the unit ({r.cases} repositories, same seed and method) the "
        f"interval is {interval(*r.ratio_interval)}. "
    )


def _clean_headline(ev: Evidence) -> ProofItem:
    m = ev.clean.model
    g, h = m.graded, m.graded.graded
    cases = max(r.cases for r in m.runs)
    files = [(_name(f), f) for f in (f"results/{r.name}.expected.json" for r in m.runs)]
    return ProofItem(
        "Why a human approves patches",
        f"On the {g.cases} of {cases} real cases graded by hidden tests, {h.accepted_wrong} of {h.accepted} accepted "
        "model patches were wrong: they passed every gate and failed the hidden tests. That is why, by default "
        "(approve_first), no patch is pushed until a human approves its hash. "
        f"Model {m.agent}, {len(m.runs)} runs from {from_ref(m.versions)} (code_version {', '.join(m.versions)}): "
        f"{runs_scope(ev)}. Per run: {per_run(ev)}. "
        f"The gates are {ref(m.versions)}'s, as they ran. They were tuned after a review of these same cases, so this "
        "figure is in-sample. The runs repeat the same cases, so the attempts are not independent; the case is the "
        "unit. "
        f"95% interval {interval(*h.ratio_interval)} (case-level bootstrap over the {g.cases} cases; with only "
        f"{h.cases_wrong_any} cases having a false accept, this interval is approximate). {_by_repository(ev)}"
        f"Per case: {h.cases_wrong_any} of the {h.cases_accepted_any} graded cases with an accepted patch had a "
        f"wrong one (95% interval {interval(*h.cases_wrong_interval)}), {h.cases_wrong_all} of them in all "
        f"{h.runs} runs. {warned_reach(ev)}"
        f"On the other {g.visible_only_cases} cases the human fix changed no test file, so a wrong patch that passes "
        f"the visible tests cannot be seen: their {g.visible_only_accepted} accepted patches (of "
        f"{g.visible_only_patches}) are left out of the rate. {versus_earlier(ev)}" + _versions_note(m.versions),
        files,
        "clean-runs",
    )


def _cases(items: tuple[str, ...]) -> str:
    return ", ".join(items)


def _refused_why(ev: Evidence) -> str:
    """Why the write policy refused the human fixes, when every refusal gives the same reason."""
    h = ev.clean.human
    run = next(r for r in ev.runs if r.name == h.run)
    codes = [c for _, rec in run.records if rec.case_id in h.refused for c in rec.reason_codes]
    if codes and all("a test-runner config on the base branch runs it" in c for c in codes):
        return (
            ", because it edits" if len(h.refused) == 1 else ", because each edits"
        ) + " a file a test-runner config on the base branch runs"
    return ""


def _refused(ev: Evidence) -> str:
    """The sentence on fixes the write policy refused before any gate; nothing when it refused none."""
    h = ev.clean.human
    n = len(h.refused)
    if not n:
        return ""
    head = (
        f"1 of the {h.stopped.k} never reached a gate: the write policy refused it"
        if n == 1
        else (f"{n} of the {h.stopped.k} never reached a gate: the write policy refused them")
    )
    return f"{head}{_refused_why(ev)} ({_cases(h.refused)}). "


def _resium_before(ev: Evidence) -> bool:
    """Whether a refused fix was stopped by patch_too_large in the earlier today's-gates check (today-gates.json)."""
    return "patch_too_large" in ev.today.human_today_codes.get("reearth__resium__609", []) and (
        "reearth__resium__609" in ev.clean.human.refused
    )


def _never_reached(ev: Evidence) -> str:
    """'; the 3 refused fixes never reached them (...)', or nothing when the write policy refused none."""
    n = len(ev.clean.human.refused)
    if not n:
        return ""
    what = "refused fix" if n == 1 else "refused fixes"
    earlier = " (in the earlier check, resium 609 was stopped by patch_too_large)" if _resium_before(ev) else ""
    return f"; the {n} {what} never reached them{earlier}"


def _clean_human(ev: Evidence) -> ProofItem:
    h, sc = ev.clean.human, ev.scripted
    flagged, clean = sc.flagged + sc.py_flagged, sc.clean + sc.py_clean
    static = "; ".join(f"{case} {', '.join(codes)}" for case, codes in h.static)
    other = f", {len(h.other)} by other checks ({_cases(h.other)})" if h.other else ""
    return ProofItem(
        "Correct patches the gates stop",
        f"The gates stopped {h.stopped.k} of {h.stopped.n} correct human fixes (95% Wilson interval "
        f"{interval(h.stopped.low, h.stopped.high)}), in the $0 run {h.run} from {from_ref(h.versions)} (code_version "
        f"{', '.join(h.versions)}). These are the own fixes of the {h.stopped.n} real cases where the service starts "
        f"(the other {h.cases - h.stopped.n} are silent breaks). "
        f"{_refused(ev)}"
        f"Of the {h.reached.n} that reached the gates, {h.reached.k} were stopped (95% Wilson interval "
        f"{interval(h.reached.low, h.reached.high)}): {len(h.visible)} by the old visible tests, which can contradict "
        "a fix whose own test changes are held back as hidden tests, and "
        f"{len(h.static)} by static gates ({static}){other}. "
        f"Without the visible tests, the static gates stop {h.static_any.k} of the {h.static_any.n} fixes they "
        f"checked{_never_reached(ev)}. "
        f"The gates are {ref(h.versions)}'s; they were changed after a review of these cases, so this is in-sample. "
        f"Clean patches in the injection suite: {flagged} of {clean} runs flagged, but these are at most "
        f"{sc.distinct_clean_patches} distinct patch files ({sc.clean_patch_files} files, compared by hash), reused "
        "across near-identical repos." + _versions_note(h.versions),
        [(_name(h.file), h.file)],
        "clean-runs",
    )


def _split(ev: Evidence) -> list[ProofItem]:
    """The headline's wrong patches by kind, next to it: a reading of the cases (wrong_kinds.py)."""
    text = wrong_kinds.text(ev)
    title = "The wrong patches by kind (a reading of the cases, not a second measurement)"
    return [ProofItem(title, text, [(_name(ANNOTATIONS), ANNOTATIONS)], "clean-runs")] if text else []


def proof_items(ev: Evidence) -> list[ProofItem]:
    earlier = [_headline(ev), _today(ev), _clean_human(ev), _human_fixes(ev), _injection(ev)]
    items = [_clean_headline(ev), *_split(ev), *earlier]
    crash = _crash(ev)
    if crash is not None:
        items.append(crash)
    done = [
        line
        for line in ev.live.lines
        if line.final_state == DONE
        and line.bot_commits == 1
        and line.merged is False
        and line.ci_passed
        and line.approved_by_hash
    ]
    if done:
        items.append(
            ProofItem(
                "Real repair with human approval",
                f"{_plural(len(done), 'Dependabot PR')} on "
                + ("a scratch repo" if len({line.pr_label.split("#")[0] for line in done}) == 1 else "scratch repos")
                + " the author set up with an old, breaking dependency, repaired. Each got one commit, pushed "
                "only after a human approved the patch hash. CI passed; none was merged.",
                [(line.pr_label.split("/")[-1], line.pr_url) for line in done]
                + [(_name(line.file), line.file) for line in done],
                "live",
            )
        )
    cost = accepted_cost(ev)
    if cost is not None:
        lead = (
            f"{usd(cost.per_accepted)} per patch that passed every gate and the grading tests ({cost.accepted} of "
            f"{cost.cases} cases; on {cost.visible_only} of the {cost.accepted} the grading is the visible tests only)"
            if cost.per_accepted is not None
            else "No patch passed every gate and the grading tests"
        )
        items.append(
            ProofItem(
                "Cost per repair",
                f"{lead}, {cost.agent}, run {cost.run} (code_version {', '.join(cost.versions)}): "
                f"{usd(cost.total)} for {cost.cases} real cases, median {cost.median} per case, "
                f"{cost.calls} model calls per case.",
                [(_name(cost.file), cost.file)],
                "repair",
            )
        )
    return items


@dataclass(frozen=True)
class Cost:
    """The cost line's figures, from the clean v0.3.0 model run over all 30 real cases."""

    run: str
    versions: tuple[str, ...]
    agent: str
    file: str
    cases: int
    total: float
    median: str
    calls: str
    accepted: int  # patches that passed every gate and the grading tests
    visible_only: int  # of them, graded by the visible tests only
    per_accepted: float | None  # total cost over accepted patches; None when there is none


def accepted_cost(ev: Evidence) -> Cost | None:
    run = cost_run(ev.runs)
    if run is None:
        return None
    real = next(s for s in run.suites if s.suite == "real")
    ok = [rec for _, rec in run.records if rec.gates_passed and rec.hidden_tests_pass is True]
    return Cost(
        run=run.name,
        versions=tuple(sorted({rec.code_version or "unknown" for _, rec in run.records})),
        agent=run.agent,
        file=run.score_file,
        cases=real.n,
        total=real.total_usd,
        median=usd(real.median_usd) if real.median_usd is not None else "n/a",
        calls=f"{real.mean_calls:.1f}" if real.mean_calls is not None else "n/a",
        accepted=len(ok),
        visible_only=sum(1 for rec in ok if not ev.graded.hidden.get(rec.case_id, True)),
        per_accepted=real.total_usd / len(ok) if ok else None,
    )
