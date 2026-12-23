"""Runs that keep failing for a reason of the service's own, not of their PR: read for the alert checks (alerts.py).

Two conditions:

- `Refused`: a run ended FAILED `model_refused` (a dead key, no credit, a retired model) in the last WINDOW_S, and no
  model call was answered after it. One run is enough: every other run meets the same refusal. An answered call is a
  usage row with the API's request id (a call that timed out has a local one); a run that merely ended well is no
  proof, since it may have waited for a person all along.
- `Failing`: the last FAILING_RUNS ended runs all ended FAILED with an outage reason or `internal_error:*`, and they
  are of at least two PRs. One PR that hits a bug may fail at each retry, so its runs alone never alert.
  Two failures can be chance (one flaky PR and one short outage); waiting for more than three would
  leave a small install, with a few bump PRs a week, without an alert.

Not counted, in either direction: SUPERSEDED and CANCELLED (the PR moved on or was closed) and
`workflow_version_retired` (an upgrade ends all runs in flight at once, as its notes say).

WINDOW_S is 24 hours: what `ddra-admin runs retry` looks back by default, so the command the alert names finds the runs.

An episode is what one alert key stands for, so a new one alerts at once and a lasting one repeats under REPEAT_S. It
begins after the last answered call (Refused), or after the last counted run that did not fail this way (Failing).
"""

from collections import Counter
from dataclasses import dataclass

from ddra.core.outage_reasons import OUTAGE_REASONS
from ddra.core.reasons import Reason
from ddra.core.states import State
from ddra.storage.db import Conn

FAILING_RUNS = 3
WINDOW_S = 24 * 3600
RETIRED = "workflow_version_retired"
MODEL_REFUSED = Reason.MODEL_REFUSED.value
_BUG = "internal_error:"
_RETRY = "then `ddra-admin runs retry`"

_NEXT = {
    MODEL_REFUSED: f"Check the Anthropic key, the credit and spend limits, and DDRA_MODEL, {_RETRY}",
    "model_unavailable": f"Check the network and Anthropic's status page, {_RETRY}",
    "github_unavailable": f"Check the network and GitHub's status page, {_RETRY}",
    "docker_unavailable": f"Check Docker (or the sandbox engine) and its free networks, {_RETRY}",
    "database_unavailable": f"Check Postgres, {_RETRY}",
}
_NEXT_OUTAGE = f"Check the service log, {_RETRY}"
_NEXT_BUG = "Read the service log: `ddra-admin runs retry` does not retry this reason"

# The counted endings, and whether each failed for a reason of the service's own.
_ENDED = (
    "WITH e AS (SELECT run_id, lower(repo) AS repo, pr_number, coalesce(reason_code, '') AS reason, updated_at,"
    " state = %(failed)s AND (coalesce(reason_code, '') = ANY(%(outage)s)"
    " OR starts_with(coalesce(reason_code, ''), %(bug)s)) AS failed"
    " FROM repair_runs WHERE terminal AND state <> ALL(%(moved_on)s) AND coalesce(reason_code, '') <> %(retired)s)"
)
_NEWEST = (
    _ENDED  # noqa: S608 - our own constant; every value is bound
    + " SELECT repo, pr_number, reason, failed, updated_at > now() - make_interval(secs => %(window)s)"
    " FROM e ORDER BY updated_at DESC, run_id DESC LIMIT %(n)s"
)
_LAST_OTHER = _ENDED + " SELECT run_id FROM e WHERE NOT failed ORDER BY updated_at DESC, run_id DESC LIMIT 1"  # noqa: S608
_REFUSED = (
    "WITH r AS (SELECT max(updated_at) AS at FROM repair_runs WHERE terminal AND state = %(failed)s"
    " AND reason_code = %(refused)s AND updated_at > now() - make_interval(secs => %(window)s))"
    " SELECT (SELECT extract(epoch FROM max(u.created_at))::text FROM usage_records u WHERE u.created_at <= r.at"
    " AND NOT starts_with(u.request_id, 'local:'))"
    " FROM r"
    " WHERE r.at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM usage_records u WHERE u.created_at > r.at"
    " AND NOT starts_with(u.request_id, 'local:'))"
)


@dataclass(frozen=True)
class Refused:
    since: str  # when the last answered call was recorded (epoch seconds), or "never"

    @property
    def key(self) -> str:
        return f"model_refused:{self.since}"

    @property
    def text(self) -> str:
        return (
            "ddra: the model API refused a call for the account or the setup (model_refused); every run will end this "
            "way. Check the Anthropic key, the credit and spend limits, and DDRA_MODEL, then `ddra-admin runs retry`"
        )


@dataclass(frozen=True)
class Failing:
    reason: str  # the most common one
    count: int  # how many of the runs ended with it
    runs: int
    after: str  # the last counted run that did not fail this way, or "none"

    @property
    def key(self) -> str:
        return f"failing:{self.after}"

    @property
    def text(self) -> str:
        step = _NEXT_BUG if self.reason.startswith(_BUG) else _NEXT.get(self.reason, _NEXT_OUTAGE)
        return f"The last {self.runs} runs ended FAILED, most often {self.reason} ({self.count} of {self.runs}). {step}"


def _params() -> dict[str, object]:
    return {
        "failed": State.FAILED.value,
        "outage": sorted(OUTAGE_REASONS),
        "bug": _BUG,
        "moved_on": [State.SUPERSEDED.value, State.CANCELLED.value],
        "retired": RETIRED,
        "refused": MODEL_REFUSED,
        "window": WINDOW_S,
        "n": FAILING_RUNS,
    }


def refused(conn: Conn) -> Refused | None:
    row = conn.execute(_REFUSED, _params()).fetchone()
    if row is None:
        return None
    return Refused(str(row[0]) if row[0] is not None else "never")


def failing(conn: Conn) -> Failing | None:
    """None too when `model_refused` is the most common reason and its own alert is on, or when all the runs ended with
    it and that alert is over: a call was answered since, so the refusals are past."""
    rows = conn.execute(_NEWEST, _params()).fetchall()
    if len(rows) < FAILING_RUNS or not all(failed and recent for *_, failed, recent in rows):
        return None
    if len({(repo, pr) for repo, pr, *_ in rows}) < 2:
        return None
    reason, count = Counter(str(row[2]) for row in rows).most_common(1)[0]  # a tie: the newest
    if reason == MODEL_REFUSED and (count == len(rows) or refused(conn) is not None):
        return None
    last = conn.execute(_LAST_OTHER, _params()).fetchone()
    return Failing(reason, count, len(rows), str(last[0]) if last else "none")
