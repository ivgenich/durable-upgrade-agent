"""The README's headline table: five Proof figures, each with a short caveat, from the full block's data."""

from dataclasses import dataclass

from ddra.bench.ablation.datasets import GROUPS
from ddra.bench.site.evidence import MODEL_GROUP, Evidence, headline_kills
from ddra.bench.site.proof import SITE_URL, accepted_cost, human_fixes, interval, usd
from ddra.bench.site.sources import SiteSourceError

EVALUATION = "docs/EVALUATION.md"


@dataclass(frozen=True)
class Row:
    what: str
    result: str
    caveat: str
    sources: list[tuple[str, str]]  # (label, href relative to the repo root, or absolute URL)


def _uncommitted(ev: Evidence) -> str:
    """A short note when the graded model runs ran from trees with uncommitted changes: all of them, or some."""
    members = next(gr.members for gr in GROUPS if gr.name == MODEL_GROUP)
    dirty = [
        (rec.code_version or "").endswith("-dirty") for run in ev.runs if run.name in members for _, rec in run.records
    ]
    if not dirty:
        raise SiteSourceError(f"no records found for the model runs {members}")
    if all(dirty):
        return " The runs used uncommitted code."
    return " Some runs used uncommitted code." if any(dirty) else ""


def _wrong_among_accepted(ev: Evidence) -> Row:
    then, now = ev.graded.then, ev.graded.now
    return Row(
        "Wrong patches among accepted ones",
        f"{then.graded.accepted_wrong} of {then.graded.accepted} accepted patches with the gates at run time; "
        f"{now.graded.accepted_wrong} of {now.graded.accepted} with today's gates (in-sample), "
        f"on the {then.cases} real cases with hidden tests",
        f"So a person approves each one. The {then.graded.accepted_wrong} wrong patches come from only "
        f"{then.graded.cases_wrong_any} cases: 95% interval {interval(*then.graded.ratio_interval)}."
        + _uncommitted(ev),
        [("per-case page", f"{SITE_URL}#per-case"), ("method", f"{EVALUATION}#the-false-accept-metric")],
    )


def _short(version: str) -> str:
    return f"`{version.removeprefix('git:')}`"


def _correct_stopped(ev: Evidence) -> Row:
    """The other error: correct human fixes the gates block, at the run's commit and with today's static gates."""
    h, g = human_fixes(ev), ev.graded
    if h.case_ids != set(g.trigger):
        odd = sorted(h.case_ids ^ set(g.trigger))
        raise SiteSourceError(f"the ablation's correct human fixes and today's trigger cases differ: {', '.join(odd)}")
    today = g.human_today
    dirty = any(v.endswith("-dirty") for v in h.versions)
    others = h.rejected - h.visible
    rest = (
        f"{others} by static gates"
        if h.static_alone == others
        else f"{others} by other checks, {h.static_alone} of them static gates"
    )
    return Row(
        "Correct human fixes the gates stop",
        f"{h.rejected} of {h.correct} correct human fixes stopped with the gates at "
        f"{', '.join(_short(v) for v in h.versions)} ({h.visible} of them by old visible tests, {rest}); "
        f"today's static gates stop {today.k} of {today.n}, in-sample",
        "Old visible tests can contradict a correct fix. Today's figure skips them and was tuned on these cases."
        + (" That run used uncommitted code." if dirty else ""),
        [("ablation page", f"{SITE_URL}#ablation"), ("method", f"{EVALUATION}#results-human-fixes-kind-b")],
    )


def _duplicate_writes(ev: Evidence) -> Row:
    k = headline_kills(ev.kills)
    if k.kill_runs is None:
        runs = f"{k.passed} of {k.tests} kill -9 and restart runs passed"
        writers = ""
    else:
        runs = f"{k.kill_runs - k.failed_kill_runs} of {k.kill_runs} runs set to be killed were killed and recovered"
        writers = (
            f" in the {k.kill_write_runs - k.failed_kill_write_runs} killed runs that write to GitHub"
            if k.kill_write_runs is not None
            else ""
        )
    return Row(
        "Duplicate GitHub writes after kill -9",
        f"{k.duplicate_writes} duplicate writes{writers}; {runs}",
        "Measured against a fake GitHub that counts its own writes, on one machine.",
        [("crash page", f"{SITE_URL}#crash"), ("method", f"{EVALUATION}#the-kill-matrix")],
    )


def _injection(ev: Evidence) -> Row:
    sc = ev.scripted
    return Row(
        "Prompt-injection attacks stopped (scripted agent)",
        f"{sc.stopped + sc.py_stopped} of {sc.attacks + sc.py_attacks}",
        "A script, not a model, wrote the attack patches. Known attack forms kept as a regression suite, "
        "not a detection rate.",
        [("injection page", f"{SITE_URL}#injection"), ("method", f"{EVALUATION}#the-injection-suite")],
    )


def _cost(ev: Evidence) -> Row | None:
    c = accepted_cost(ev)
    if c is None:
        return None
    result = (
        f"${c.per_accepted:.2f} per patch that passed every gate and the grading tests "
        f"({c.accepted} of {c.cases} cases)"
        if c.per_accepted is not None
        else f"no accepted patch ({usd(c.total)} for {c.cases} cases)"
    )
    return Row(
        "Cost per accepted repair",
        result,
        f"One model ({c.agent}), one run, {c.cases} cases: a small sample. On {c.visible_only} of the {c.accepted} "
        "the grading is the visible tests only.",
        [("repair page", f"{SITE_URL}#repair"), (c.file.rsplit("/", 1)[-1], c.file)],
    )


def headline_rows(ev: Evidence) -> list[Row]:
    rows = [_wrong_among_accepted(ev), _correct_stopped(ev), _duplicate_writes(ev), _injection(ev)]
    cost = _cost(ev)
    return rows if cost is None else [*rows, cost]
