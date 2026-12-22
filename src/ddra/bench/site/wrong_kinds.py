"""The headline's wrong patches, split by the `kind` in results/false-accepts.json.

The count and the test results are measured. The kind is not: a person read each patch and its hidden tests. So the
split sits beside the headline and never replaces it or takes a patch out of it. Every number here comes from the
records and the annotations; a patch with no annotation is counted as not annotated.
"""

from collections import Counter
from dataclasses import dataclass

from ddra.bench.records import RunRecord
from ddra.bench.site.clean import label
from ddra.bench.site.evidence import Evidence
from ddra.bench.site.repair import KINDS, FalseAccept
from ddra.security import tests_only


@dataclass(frozen=True)
class WrongKinds:
    total: int  # the headline's wrong patches
    redesign: int  # annotated behavioural_mismatch
    incorrect: tuple[str, ...]  # annotated incorrect_patch: "case in run C"
    unannotated: int
    visible_passed: int  # measured: the visible tests passed as run after the patch
    tests_untouched: int  # measured: the patch edits no test file
    not_stored: tuple[str, ...]  # "case in run C" of each whose record keeps no patch body


def wrong_kinds(ev: Evidence) -> WrongKinds:
    wrong = set(ev.clean.model.wrong)
    names = {r.name for r in ev.clean.model.runs}
    notes: list[tuple[str, FalseAccept]] = [
        (label(f.run), f) for f in ev.false_accepts if f.run in names and (label(f.run), f.case) in wrong
    ]
    records: list[tuple[str, RunRecord]] = [
        (label(run.name), rec)
        for run in ev.runs
        if run.name in names
        for _, rec in run.records
        if (label(run.name), rec.case_id) in wrong
    ]
    kinds = Counter(f.kind for _, f in notes)
    return WrongKinds(
        total=len(wrong),
        redesign=kinds[KINDS["behavioural_mismatch"]],
        incorrect=tuple(f"{f.case} in run {run}" for run, f in notes if f.kind == KINDS["incorrect_patch"]),
        unannotated=len(wrong) - sum(n for kind, n in kinds.items() if kind),
        visible_passed=sum(rec.visible_after_rc == 0 for _, rec in records),
        tests_untouched=sum(not any(tests_only.is_test(p) for p in rec.edited_files) for _, rec in records),
        not_stored=tuple(
            f"{rec.case_id} in run {run}" for run, rec in records if rec.patch_diff is None and rec.patch_b64 is None
        ),
    )


def _rest(k: WrongKinds) -> str:
    return f", {k.unannotated} not annotated yet" if k.unannotated else ""


def short(ev: Evidence) -> str:
    """For the README table's result cell; empty when no patch is wrong."""
    k = wrong_kinds(ev)
    if not k.total:
        return ""
    return (
        f". By reading, not measured: {k.redesign} keep the old behaviour where the hidden tests check a redesign, "
        f"{len(k.incorrect)} incorrect{_rest(k)}"
    )


def text(ev: Evidence) -> str:
    """The split with its limits, for the README and the full Proof block; empty when no patch is wrong."""
    k = wrong_kinds(ev)
    if not k.total:
        return ""
    named = f" ({', '.join(k.incorrect)})" if k.incorrect else ""
    stored = (
        f" No patch is stored for {', '.join(k.not_stored)}, so there the reading rests on this repo's own annotation."
        if k.not_stored
        else ""
    )
    passed = "all" if k.visible_passed == k.total else f"{k.visible_passed} of"
    return (
        f"Measured: {passed} {k.total} wrong patches pass the visible tests as run after the patch, and all {k.total} "
        f"fail the maintainers' hidden tests. {k.tests_untouched} of the {k.total} edit no test file. "
        f"Read, not measured, is why they fail: {k.redesign} are annotated as a valid fix that keeps the old "
        f"behaviour, where the hidden tests check the maintainer's redesign, and {len(k.incorrect)} as an incorrect "
        f"patch{named}{_rest(k)}. Limits: one author wrote the annotations, by reading the patches and the tests, not "
        f"by running them; the records keep no hidden-test output.{stored} All {k.total} stay in the headline."
    )
