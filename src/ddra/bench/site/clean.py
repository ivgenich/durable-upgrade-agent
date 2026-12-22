"""The clean reruns from tag v0.3.0: the README's wrong-patch, correct-fix and cost rows come from these records.

Every record in these runs names a commit (`code_version` git:v0.3.0, no `dirty_diff`), unlike paid runs 2 to 4 and
reference run 3. The gates are v0.3.0's, as they ran; they were tuned after a review of these same cases, so the
figures are in-sample. Runs A and B cover the 17 real cases with hidden tests; run C covers all 30.

Acceptance is the ablation's production configuration (every gate, C0) on each record's `findings_by_gate`, checked
against the recorded `gates_passed`. A human fix the write policy refused was never written, so no gate ran on it:
it is counted as stopped, apart from the gates' own stops. The model patches are also counted under the default
`approve_first`, where the warn-route findings (verification.warnings) go to the approver instead of stopping the run.
No model, Docker or network.
"""

import re
from collections import Counter
from dataclasses import dataclass, replace

from ddra.bench.ablation import gate_map
from ddra.bench.ablation.cases import CaseLevel
from ddra.bench.ablation.configs import BY_ID, C0
from ddra.bench.ablation.datasets import Dataset, Kind
from ddra.bench.ablation.items import Item, record_item
from ddra.bench.ablation.regrade import accepted
from ddra.bench.graded import Count, Graded, Split, count, repo_of, split
from ddra.bench.records import RunRecord
from ddra.bench.site.repair import Run
from ddra.bench.site.sources import SiteSourceError
from ddra.verification.warnings import WARN_UNDER_APPROVE_FIRST

MODEL_RUNS = ("real-sonnet-5-5-v030-runA", "real-sonnet-5-5-v030-runB", "real-sonnet-5-5-v030-runC")
COST_RUN = "real-sonnet-5-5-v030-runC"  # the one model run over all 30 real cases
HUMAN_RUN = "real-reference-v030"
REFUSED = "policy:"  # reason-code prefix of a write the write policy refused (bench.agents.scripted)


@dataclass(frozen=True)
class RunFigure:
    name: str
    label: str  # "A", "B", "C"
    cases: int  # cases the run covered
    graded: CaseLevel  # on its cases with hidden tests


@dataclass(frozen=True)
class CleanModel:
    runs: tuple[RunFigure, ...]
    agent: str
    versions: tuple[str, ...]
    graded: Split  # every run pooled: the case is the unit
    approve_first: Split  # the same, with the warn-route findings not blocking (the default policy)
    wrong: tuple[tuple[str, str], ...]  # (run letter, case) of each accepted wrong patch on a case with hidden tests
    stopped_wrong: tuple[tuple[str, str], ...]  # (run letter, case) of each wrong patch the gates stopped, same cases
    # (a stop on the agent's own budget is not counted: no gate stopped it)
    warned_wrong: tuple[tuple[str, str], ...]  # of the wrong patches stopped, those approve_first lets through
    total_usd: float


@dataclass(frozen=True)
class CleanHuman:
    run: str
    file: str  # its score file
    versions: tuple[str, ...]
    cases: int  # every case in the run
    stopped: Count  # trigger cases (the service starts) whose correct human fix was not accepted
    refused: tuple[str, ...]  # of them, refused by the write policy before any gate ran
    reached: Count  # stopped, among the fixes that reached the gates
    visible: tuple[str, ...]  # stopped by the old visible tests
    static: tuple[tuple[str, tuple[str, ...]], ...]  # stopped by a static gate (visible tests passed): case, codes
    other: tuple[str, ...]  # stopped by any other check
    static_any: Count  # fixes the static gates checked (not refused) that a static gate fired on, with or without the
    # visible tests


@dataclass(frozen=True)
class CleanRuns:
    model: CleanModel
    human: CleanHuman


def top_repo(m: CleanModel) -> tuple[str, int, int] | None:
    """The repository with the most accepted wrong patches: its name, how many, and on how many of its cases. None
    when no repository has more than one."""
    if not m.wrong:
        return None
    repo, n = min(Counter(repo_of(case) for _, case in m.wrong).items(), key=lambda kv: (-kv[1], kv[0]))
    return (repo, n, len({case for _, case in m.wrong if repo_of(case) == repo})) if n > 1 else None


def label(name: str) -> str:
    """The run's letter: `real-sonnet-5-5-v030-runA` -> `A`."""
    return name.rsplit("-run", 1)[-1]


def versions(runs: list[Run]) -> tuple[str, ...]:
    return tuple(sorted({rec.code_version or "unknown" for run in runs for _, rec in run.records}))


def _pick(runs: list[Run], names: tuple[str, ...]) -> list[Run]:
    found = {r.name: r for r in runs}
    if missing := [n for n in names if n not in found]:
        raise SiteSourceError(f"results/: clean run folders not found: {', '.join(missing)}")
    return [found[n] for n in names]


def _item(run: Run, kind: Kind, rel: str, rec: RunRecord) -> Item:
    ds = Dataset(run.name, kind, f"results/{run.name}", "records", "npm", scripted=kind == "B")
    item = record_item(ds, rel.rsplit("/", 1)[-1], rec, {})
    if accepted(item, BY_ID[C0].enabled) is not rec.gates_passed:
        raise SiteSourceError(f"{rel}: its findings_by_gate do not give its recorded gates_passed")
    return item


def _warned_only(item: Item, rec: RunRecord) -> Item:
    """The item under approve_first: a gate whose only findings are warn-route codes does not stop the run."""
    fired = dict(item.fired)
    for gate, codes in (rec.findings_by_gate or {}).items():
        if codes:
            fired[gate] = not set(codes) <= WARN_UNDER_APPROVE_FIRST
    return replace(item, fired=fired)


def _model(runs: list[Run], hidden: dict[str, bool]) -> CleanModel:
    enabled = BY_ID[C0].enabled

    def graded(run: Run, approve_first: bool = False) -> list[Graded]:
        items = []
        for rel, rec in run.records:
            item = _item(run, "A", rel, rec)
            items.append(_warned_only(item, rec) if approve_first else item)
        return [
            Graded(i.case_id, i.label, accepted(i, enabled) is True, bool(i.fired.get(gate_map.AGENT_DONE)))
            for i in items
        ]

    try:
        per_run = tuple(
            RunFigure(
                r.name, label(r.name), len({rec.case_id for _, rec in r.records}), split(graded(r), hidden).graded
            )
            for r in runs
        )
        pooled = split([g for r in runs for g in graded(r)], hidden)
        approve_first = split([g for r in runs for g in graded(r, approve_first=True)], hidden)
    except ValueError as exc:
        raise SiteSourceError(f"clean model runs: {exc}") from exc
    agents = sorted({r.agent for r in runs})
    return CleanModel(
        runs=per_run,
        agent=", ".join(agents),
        versions=versions(runs),
        graded=pooled,
        approve_first=approve_first,
        wrong=tuple(
            (label(r.name), g.case_id)
            for r in runs
            for g in graded(r)
            if g.accepted and g.label == "incorrect" and hidden.get(g.case_id)
        ),
        stopped_wrong=tuple(
            (label(r.name), g.case_id)
            for r in runs
            for g in graded(r)
            if not g.accepted and not g.agent_unfinished and g.label == "incorrect" and hidden.get(g.case_id)
        ),
        warned_wrong=tuple(
            (label(r.name), b.case_id)
            for r in runs
            for b, a in zip(graded(r), graded(r, approve_first=True), strict=True)
            if a.accepted and not b.accepted and b.label == "incorrect" and hidden.get(b.case_id)
        ),
        total_usd=sum(s.total_usd for r in runs for s in r.suites if s.suite == "real"),
    )


def _human(run: Run, trigger: tuple[str, ...]) -> CleanHuman:
    by_case = {rec.case_id: (rel, rec) for rel, rec in run.records}
    if missing := sorted(set(trigger) - set(by_case)):
        raise SiteSourceError(f"{run.name}: no record for the trigger cases {', '.join(missing)}")
    refused, visible, other = [], [], []
    static: list[tuple[str, tuple[str, ...]]] = []
    static_any = 0
    for case in trigger:
        rel, rec = by_case[case]
        if not rec.edited_files and any(c.startswith(REFUSED) for c in rec.reason_codes):
            refused.append(case)
            continue
        item = _item(run, "B", rel, rec)
        if item.label != "correct":
            raise SiteSourceError(f"{rel}: a human fix on a trigger case must pass its grading tests")
        codes = tuple(sorted({c for g in gate_map.STATIC_GATES for c in (rec.findings_by_gate or {}).get(g) or []}))
        static_any += bool(codes)
        if rec.gates_passed:
            continue
        if item.fired.get(gate_map.VISIBLE):
            visible.append(case)
        elif codes:
            static.append((case, codes))
        else:
            other.append(case)
    stopped = len(refused) + len(visible) + len(static) + len(other)
    reached = len(trigger) - len(refused)
    return CleanHuman(
        run=run.name,
        file=run.score_file,
        versions=versions([run]),
        cases=len(run.records),
        stopped=count(stopped, len(trigger)),
        refused=tuple(refused),
        reached=count(stopped - len(refused), reached),
        visible=tuple(visible),
        static=tuple(static),
        other=tuple(other),
        static_any=count(static_any, reached),
    )


def clean_runs(runs: list[Run], hidden: dict[str, bool], trigger: tuple[str, ...]) -> CleanRuns:
    return CleanRuns(_model(_pick(runs, MODEL_RUNS), hidden), _human(_pick(runs, (HUMAN_RUN,))[0], trigger))


def uncommitted(versions: tuple[str, ...]) -> bool:
    return any(v.endswith("-dirty") for v in versions)


def ref(versions: tuple[str, ...]) -> str:
    """The code the records name, for prose: `v0.3.0` from git:v0.3.0 (a -dirty suffix dropped; the caller says
    so separately)."""
    return ", ".join(sorted({v.removeprefix("git:").removesuffix("-dirty") for v in versions}))


def from_ref(versions: tuple[str, ...]) -> str:
    """'tag v0.3.0' for a release tag, else the commit or hash as recorded."""
    r = ref(versions)
    return f"tag {r}" if re.fullmatch(r"v\d+(\.\d+)*", r) else r
