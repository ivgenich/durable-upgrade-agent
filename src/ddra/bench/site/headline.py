"""The README's headline table: five Proof figures, each with a short caveat, from the full block's data."""

from dataclasses import dataclass

from ddra.bench.site import wrong_kinds
from ddra.bench.site.clean import label, ref, top_repo, uncommitted
from ddra.bench.site.evidence import Evidence, headline_kills
from ddra.bench.site.proof import SITE_URL, accepted_cost, interval, intervals_overlap, per_run, usd
from ddra.bench.site.repair import ANNOTATIONS

EVALUATION = "docs/EVALUATION.md"
CLEAN_ANCHOR = "the-clean-rerun-at-v030"  # GitHub's id for "## The clean rerun at v0.3.0"


@dataclass(frozen=True)
class Row:
    what: str
    result: str
    caveat: str
    sources: list[tuple[str, str]]  # (label, href relative to the repo root, or absolute URL)


def _at(versions: tuple[str, ...]) -> str:
    return ", ".join(f"`{v.removeprefix('git:')}`" for v in versions)


def _uncommitted(versions: tuple[str, ...]) -> str:
    """A short note when a run behind a row ran from a tree with uncommitted changes."""
    return " The runs used uncommitted code." if uncommitted(versions) else ""


def _wrong_among_accepted(ev: Evidence) -> Row:
    m = ev.clean.model
    g = m.graded.graded
    letters = [r.label for r in m.runs]
    names = ", ".join(letters[:-1]) + f" and {letters[-1]}" if len(letters) > 1 else letters[0]
    return Row(
        "Wrong patches among accepted ones",
        f"{g.accepted_wrong} of {g.accepted} accepted patches, from {g.cases_wrong_any} cases (95% interval "
        f"{interval(*g.ratio_interval)}), on the {m.graded.cases} real cases with hidden tests: runs {names} at "
        f"{_at(m.versions)} ({per_run(ev)}), with the gates of {ref(m.versions)} (in-sample)"
        + _by_repository(ev)
        + wrong_kinds.short(ev),
        "A person approves each one." + _versus(ev) + _uncommitted(m.versions),
        [
            ("clean runs page", f"{SITE_URL}#clean-runs"),
            ("method", f"{EVALUATION}#{CLEAN_ANCHOR}"),
            (ANNOTATIONS.rsplit("/", 1)[-1], ANNOTATIONS),
        ],
    )


def _by_repository(ev: Evidence) -> str:
    """How many of the wrong patches come from one repository, and the interval with the repository as the unit."""
    m = ev.clean.model
    top = top_repo(m)
    if top is None:
        return ""
    return (
        f". {top[1]} of the {len(m.wrong)} come from one repository ({top[0]}); with the repository as the unit the "
        f"interval is {interval(*m.graded.by_repo.ratio_interval)}"
    )


def _versus(ev: Evidence) -> str:
    """The comparison with runs 2 to 4, with the gates as they ran and under today's, short enough for the caveat."""
    old, now = ev.graded.then.graded, ev.graded.now.graded
    overlap = intervals_overlap(ev)
    if overlap is None:
        return ""
    differs = now.accepted and (now.accepted_wrong, now.accepted) != (old.accepted_wrong, old.accepted)
    today = f" ({now.accepted_wrong} of {now.accepted} under today's gates)" if differs else ""
    earlier = f" Runs 2 to 4 gave {old.accepted_wrong} of {old.accepted}{today}"
    clean = "" if uncommitted(ev.clean.model.versions) else " Now on clean code."
    if overlap:
        return f"{earlier}; intervals too wide to tell apart.{clean}"
    return f"{earlier}; not every interval overlaps.{clean}"


def _correct_stopped(ev: Evidence) -> Row:
    """The other error: correct human fixes the gates stop, in the clean v0.3.0 run of the human fixes."""
    h = ev.clean.human
    parts = [f"{len(h.visible)} by old visible tests", f"{len(h.static)} by static gates"]
    if h.other:
        parts.append(f"{len(h.other)} by other checks")
    if h.refused:
        parts.append(f"{len(h.refused)} refused by the write policy before any gate")
    return Row(
        "Correct human fixes the gates stop",
        f"{h.stopped.k} of {h.stopped.n} correct human fixes stopped with the gates at {_at(h.versions)} "
        f"({', '.join(parts)}); {h.reached.k} of {h.reached.n} that reached the gates; "
        f"static gates alone: {h.static_any.k} of the {h.static_any.n} they checked, in-sample",
        "Old visible tests can contradict a correct fix. The gates were tuned on these cases."
        + _uncommitted(h.versions),
        [
            ("clean runs page", f"{SITE_URL}#clean-runs"),
            (h.file.rsplit("/", 1)[-1], h.file),
            ("method", f"{EVALUATION}#{CLEAN_ANCHOR}"),
        ],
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
    run = f"run {label(c.run)} at {_at(c.versions)}"
    result = (
        f"{usd(c.per_accepted)} per patch that passed every gate and the grading tests "
        f"({c.accepted} of {c.cases} cases), {run}"
        if c.per_accepted is not None
        else f"no accepted patch ({usd(c.total)} for {c.cases} cases), {run}"
    )
    return Row(
        "Cost per accepted repair",
        result,
        f"One model ({c.agent}), one run, {c.cases} cases: a small sample. On {c.visible_only} of the {c.accepted} "
        "the grading is the visible tests only." + _uncommitted(c.versions),
        [("repair page", f"{SITE_URL}#repair"), (c.file.rsplit("/", 1)[-1], c.file)],
    )


def headline_rows(ev: Evidence) -> list[Row]:
    rows = [_wrong_among_accepted(ev), _correct_stopped(ev), _duplicate_writes(ev), _injection(ev)]
    cost = _cost(ev)
    return rows if cost is None else [*rows, cost]
