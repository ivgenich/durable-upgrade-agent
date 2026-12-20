"""Repair registered cases on their frozen heads with the bench repair path, in the sandbox. Never touches GitHub.

Which cases: every "case" record with no repair and no grade yet, registered at most `max_age_hours` ago, in ledger
order. Nothing about a case's result can change whether it is tried; a case left over when the night's cap is
reached stays unrepaired and is still counted (the report labels it). A repair is written to the ledger as soon as
it ends, so a restart never pays for the same case twice, and the ledger refuses a second repair or one after a
grade (ledger.check_order).

A case whose sandbox install fails ends NOT_REPAIRABLE: install failed, booked at $0. The install runs in
bench.run.run_case before any test run and before the agent, so no model call can have happened; the install
rules (lockfile pin check, registry-only proxy) are not relaxed. A case whose lockfile resolves a package from a host
that proxy blocks (ddra.shadow.lock_hosts) ends earlier, at build: NOT_REPAIRABLE: lockfile host blocked, also $0.
Any other failure books what the model calls cost up to the error, as the SpendMeter recorded them
(ddra.shadow.spend): $0 when no call started, the case cap only when a started call's usage is unknown.
Without a meter the spend is not observable, so a failure books the case cap.
Every Exception from an attempt ends in a row; after one that the next case would repeat (a refused key, an
unpriced model, an error this code does not expect) the night stops (ddra.shadow.failure).

The patch is kept as a unified diff against the frozen head under results/shadow/patches/ when it carries little
upstream text (bench.fingerprint.keepable); that diff is what the grader applies later.
"""

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ddra.bench import fingerprint, provenance
from ddra.bench.agents import AgentReport
from ddra.bench.cases import Case
from ddra.bench.records import RunRecord
from ddra.bench.run import Agent, InstallFailedError, run_case
from ddra.core.paths import work_dir
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.shadow import build, failure, ledger, lock_hosts
from ddra.shadow.caps import Caps
from ddra.shadow.ledger import CaseRecord, RepairRecord
from ddra.shadow.spend import SpendMeter

MAX_AGE_HOURS = 48
REPAIRABLE = frozenset({"npm", "yarn"})
# One attempt: the run record, the patched files' base bytes and the patch (path -> bytes).
Attempt = Callable[[CaseRecord], tuple[RunRecord, dict[str, bytes], dict[str, bytes]]]


def _when(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def to_repair(records: list[ledger.Record], now: datetime, max_age_hours: float = MAX_AGE_HOURS) -> list[CaseRecord]:
    """Registered cases with no repair and no grade, young enough, of an ecosystem the sandbox repairs; ledger order."""
    done = set(ledger.repairs(records)) | ledger.graded_ids(records)
    oldest = now - timedelta(hours=max_age_hours)
    return [c for c in ledger.cases(records)
            if c.case_id not in done and c.ecosystem in REPAIRABLE and _when(c.discovered_at) >= oldest]  # fmt: skip


def spent_today(records: list[ledger.Record], now: datetime) -> float:
    """The model cost of every repair the ledger records for `now`'s UTC day: the night cap is a day cap."""
    day = now.astimezone(UTC).date()
    return sum(r.cost_usd for r in ledger.repairs(records).values() if _when(r.ran_at).astimezone(UTC).date() == day)


def gates_of(record: RunRecord) -> dict[str, str]:
    """Gate name -> passed | failed: <codes> | not_run, plus "all" for the run's own verdict."""
    out = {
        gate: "not_run" if codes is None else "passed" if not codes else "failed: " + ",".join(codes)[:200]
        for gate, codes in sorted((record.findings_by_gate or {}).items())
    }
    return out | {"all": "passed" if record.gates_passed else "failed"}


def sandbox_attempt(agent: Agent, *, provider: str, model: str, effort: str, pricing_version: str,
                    root: Path | None = None) -> Attempt:  # fmt: skip
    """The production attempt: build the case from git, run bench.run.run_case on it, and keep the agent's patch."""

    def attempt(record: CaseRecord) -> tuple[RunRecord, dict[str, bytes], dict[str, bytes]]:
        case = build.build(record, root=root)
        captured: dict[str, dict[str, bytes]] = {}

        def keep_patch(c: Case, tree: CanonicalTree, check: Callable[[], CheckResult], failure: str) -> AgentReport:
            report = agent(c, tree, check, failure)
            captured["patch"] = dict(tree.patch().files)
            return report

        run = run_case(case, keep_patch, provider=provider, model=model, effort=effort,
                       pricing_version=pricing_version, image=case.image, work=work_dir("bench"),
                       test_cmd=case.test_cmd, suite="real")  # fmt: skip
        patch = captured.get("patch", {})
        base = {p: (case.repo_dir / p).read_bytes() for p in patch if (case.repo_dir / p).is_file()}
        return run, base, patch

    return attempt


def _patch_name(record: CaseRecord) -> str:
    return f"{build.folder_name(record)}.diff"


def _failed(record: CaseRecord, ran_at: str, model: str, end_state: str, cost: float) -> RepairRecord:
    return RepairRecord(case_id=record.case_id, ran_at=ran_at, model=model, patch_path=None, patch_sha256=None,
                        gates={}, end_state=end_state[: failure.MAX_STATE], cost_usd=cost,
                        code_version=provenance.code_version(), dirty_diff=provenance.dirty_diff())  # fmt: skip


def _finished_cost(run: RunRecord, meter: SpendMeter | None) -> float:
    """The run's own cost (the agent's budget), or the meter's if it saw more: never less than the priced calls."""
    return round(max(run.usd, meter.known_usd if meter is not None else 0.0), 6)


def repair_one(record: CaseRecord, attempt: Attempt, *, patches: Path, model: str, caps: Caps,
               now: datetime, meter: SpendMeter | None = None) -> RepairRecord:  # fmt: skip
    """One case. `meter` must be the one the paid provider reports to; it is reset here before the attempt."""
    return _repair(record, attempt, patches=patches, model=model, caps=caps, now=now, meter=meter)[0]


def _booked(model: str, caps: Caps, meter: SpendMeter | None) -> float:
    return 0.0 if model == "mock" else caps.case_usd if meter is None else meter.booking(caps.case_usd)


def _repair(record: CaseRecord, attempt: Attempt, *, patches: Path, model: str, caps: Caps, now: datetime,
            meter: SpendMeter | None) -> tuple[RepairRecord, bool]:  # fmt: skip
    """(the row, whether the night must stop after it). Every Exception ends in a row (ddra.shadow.failure)."""
    ran_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    if meter is not None:
        meter.reset()
    try:
        run, base, patch = attempt(record)
    except lock_hosts.BlockedHostError as exc:
        # Found at build, before the install and the agent: nothing was paid (a meter that saw a call says otherwise).
        cost = 0.0 if meter is None else _booked(model, caps, meter)
        state = f"{ledger.HOST_BLOCKED}: {', '.join(exc.hosts)}"
        return _failed(record, ran_at, model, failure.clean(state), cost), False
    except InstallFailedError as exc:
        # The install runs before the agent: nothing was paid. A meter that saw a call says otherwise; trust it.
        cost = 0.0 if meter is None else _booked(model, caps, meter)
        return _failed(record, ran_at, model, failure.install_state(ledger.NOT_INSTALLED, exc), cost), False
    except Exception as exc:  # every failure books its spend in a row; failure.stops_night decides what follows
        row = _failed(record, ran_at, model, failure.error_state(exc), _booked(model, caps, meter))
        return row, failure.stops_night(exc)
    end_state = run.outcome.value
    path = digest = None
    if patch:
        diff = fingerprint.keepable(fingerprint.unified(base, patch))
        if diff is None:
            end_state += " (patch not kept: too much upstream text)"
        else:
            patches.mkdir(parents=True, exist_ok=True)
            (patches / _patch_name(record)).write_text(diff, encoding="utf-8")
            path = (ledger.PATCHES / _patch_name(record)).as_posix()
            digest = hashlib.sha256(diff.encode("utf-8")).hexdigest()
    row = RepairRecord(case_id=record.case_id, ran_at=ran_at, model=model, patch_path=path, patch_sha256=digest,
                       gates=gates_of(run), end_state=end_state, cost_usd=_finished_cost(run, meter),
                       code_version=provenance.code_version(), dirty_diff=provenance.dirty_diff())  # fmt: skip
    return row, False


def repair_all(ledger_path: Path, attempt: Attempt, *, patches: Path, model: str, caps: Caps,
               now: Callable[[], datetime] = lambda: datetime.now(UTC), max_age_hours: float = MAX_AGE_HOURS,
               log: Callable[[str], None] = print, meter: SpendMeter | None = None) -> list[RepairRecord]:  # fmt: skip
    """Repair every eligible case until the day's cap would be passed (counting what the ledger already shows for
    this UTC day). Each repair is appended when it ends."""
    records = ledger.read(ledger_path)
    todo = to_repair(records, now(), max_age_hours)
    spent = spent_today(records, now())  # a re-run on the same UTC day starts from what that day already spent
    if spent:
        log(f"already spent today (UTC): ${spent:.4f}")
    done: list[RepairRecord] = []
    for record in todo:
        if not caps.may_start(spent):
            log(f"stop: the next case could pass the ${caps.night_usd:.2f} night cap (spent ${spent:.4f}); "
                f"{len(todo) - len(done)} left unrepaired")  # fmt: skip
            break
        result, stop = _repair(record, attempt, patches=patches, model=model, caps=caps, now=now(), meter=meter)
        ledger.append(ledger_path, [result])
        spent += result.cost_usd
        done.append(result)
        log(f"REPAIR {record.case_id} {result.end_state} ${result.cost_usd:.4f}")
        if stop:
            log(f"stop: the next case would fail the same way; {len(todo) - len(done)} left unrepaired")
            break
    log(f"repaired {len(done)} of {len(todo)} eligible; spent ${spent:.4f}")
    return done
