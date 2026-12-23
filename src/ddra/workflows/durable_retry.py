"""Wait out an outage durably: call a step again after DBOS.sleep, for about half an hour, then give up with a
specific reason instead of `internal_error`.

Used from workflow code, never inside a step: each attempt is its own recorded step and each wait a recorded
sleep, so a restart in the middle resumes the schedule instead of starting it over, and a replay repeats nothing.
A failed attempt records no usage row (the model step raises before it writes one), so a retry charges nothing.
"""

from collections.abc import Callable

from dbos import DBOS

from ddra.core.reasons import Reason
from ddra.github.retry import TRANSIENT
from ddra.sandbox.docker_host import DockerUnavailableError
from ddra.sandbox.egress_proxy import NetworkPoolExhaustedError

# Between step attempts, after each step's own short in-step retries: 27.5 minutes of waiting in all.
OUTAGE_DELAYS_S: tuple[float, ...] = (30.0, 60.0, 120.0, 240.0, 300.0, 300.0, 300.0, 300.0)


class OutageError(RuntimeError):
    """The outside service stayed unavailable through the whole schedule. `reason` is the run's reason code.
    Only plain strings in args: DBOS pickles a step's or workflow's error, and unpickling re-calls __init__(*args)."""

    reason = "service_unavailable"

    def __init__(self, detail: str = "") -> None:
        super().__init__(detail)


class ModelUnavailableError(OutageError):
    """The model API kept answering 429/5xx/overloaded or could not be reached."""

    reason = "model_unavailable"


class ModelRefusedError(OutageError):
    """The model API refused the operator's key, account or model id (model_refusal.py). Not waited out: `model`
    below retries only ModelUnavailableError, since a dead key or an empty balance does not heal in half an hour,
    and each run would hold its place under the active-run limit for that time. `detail` is the API error's type
    name only."""

    reason = Reason.MODEL_REFUSED.value


class GitHubUnavailableError(OutageError):
    """GitHub kept answering 5xx or a rate limit, or could not be reached."""

    reason = "github_unavailable"


class SandboxUnavailableError(OutageError):
    """Docker stayed down (on a Mac, Docker Desktop did not start: sandbox/docker_host.py), or kept refusing an
    install's network because its address pools stayed used up (sandbox/egress_proxy.py)."""

    reason = "docker_unavailable"


def durable_retry[R](
    call: Callable[[], R],
    *,
    transient: tuple[type[Exception], ...],
    unavailable: type[OutageError],
    delays_s: tuple[float, ...] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> R:
    sleep = sleep or DBOS.sleep
    for delay in OUTAGE_DELAYS_S if delays_s is None else delays_s:
        try:
            return call()
        except transient:
            sleep(delay)
    try:
        return call()
    except transient as exc:
        raise unavailable(f"{type(exc).__name__}: {exc}"[:300]) from exc


def github[R](call: Callable[[], R], *, sleep: Callable[[float], None] | None = None) -> R:
    """A GitHub read (or marker-checked post) step, retried through a GitHub outage."""
    return durable_retry(call, transient=TRANSIENT, unavailable=GitHubUnavailableError, sleep=sleep)


def model[R](call: Callable[[], R], *, sleep: Callable[[float], None] | None = None) -> R:
    """A model step (it raises ModelUnavailableError for a transient API error), retried through an outage."""
    return durable_retry(call, transient=(ModelUnavailableError,), unavailable=ModelUnavailableError, sleep=sleep)


SANDBOX_TRANSIENT: tuple[type[Exception], ...] = (DockerUnavailableError, NetworkPoolExhaustedError)


def sandbox[R](call: Callable[[], R], *, sleep: Callable[[float], None] | None = None) -> R:
    """A sandbox step (install or check) whose Docker daemon was not up, retried while Docker starts, or whose
    install found Docker's network address pools used up, retried while other installs end and free them. Only
    these are waited out: any other SandboxInfraError (a work area too small) would fail again.

    Replay: a step that failed on a used-up pool before NetworkPoolExhaustedError existed recorded a plain
    EgressError, which is not in SANDBOX_TRANSIENT, so its replay takes the path it took then (dbos_setup.py)."""
    return durable_retry(call, transient=SANDBOX_TRANSIENT, unavailable=SandboxUnavailableError, sleep=sleep)


def until_clear(call: Callable[[], str], *, sleep: Callable[[float], None] | None = None) -> str:
    """A comment step that returns its ledger status (outcome_steps, handover_steps) and says UNKNOWN while GitHub is
    unclear: called again after each outage delay. Returns the last status, UNKNOWN if it never cleared."""
    sleep = sleep or DBOS.sleep
    for delay in OUTAGE_DELAYS_S:
        status = call()
        if status != "UNKNOWN":
            return status
        sleep(delay)
    return call()
