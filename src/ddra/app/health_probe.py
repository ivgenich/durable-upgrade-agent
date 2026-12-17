"""Read the live inputs for /healthz (app/health.py decides): one short database connection, the loops' last
ticks, and the sandbox runtime check, whose `docker info` result is kept for SANDBOX_TTL_S.

The lock check runs on that short connection, not on the lock's own: it asks pg_locks whether the lock's backend
still holds the key, so a hung lock connection cannot hang /healthz.
"""

import logging
import threading
import time
from collections.abc import Callable

import psycopg

from ddra.app import health, instance_lock
from ddra.app.ops_state import OpsState
from ddra.sandbox import runtime_check
from ddra.storage.db import connect

CONNECT_TIMEOUT_S = 5
STATEMENT_TIMEOUT_MS = 5000
log = logging.getLogger(__name__)
SANDBOX_TTL_S = 60.0
NOT_CHECKED = "not checked yet"
UNREACHABLE = "sandbox engine not reachable"
TLS_FAILED = "sandbox engine TLS handshake failed"

SandboxCheck = Callable[[str, str | None], None]  # runtime_check.check: raises when the runtime is not there


def _in_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="ddra-sandbox-probe", daemon=True).start()


class SandboxCache:
    """The sandbox runtime check, refreshed off the request path: a stale answer starts one background `docker
    info` and the request gets the last answer at once ("not checked yet" until one has come back). So an engine that
    hangs cannot hold /healthz, or the container's liveness check that reads it."""

    def __init__(
        self,
        check: SandboxCheck = runtime_check.check,
        ttl_s: float = SANDBOX_TTL_S,
        spawn: Callable[[Callable[[], None]], None] = _in_thread,
    ) -> None:
        self._check = check
        self._ttl_s = ttl_s
        self._spawn = spawn
        self._at: float | None = None
        self._running = False
        self._spawn_failed = False  # logged once per run of failures, not every call
        self._result = NOT_CHECKED
        self._lock = threading.Lock()

    def result(self, configured: str, required: str | None, now: float) -> str:
        if required is None:
            return "off"
        with self._lock:
            start = not self._running and (self._at is None or now - self._at >= self._ttl_s)
            if start:
                self._running, self._at = True, now
        if start:
            try:
                self._spawn(lambda: self._refresh(configured, required))
            except Exception:  # no thread: keep the last answer and let the next call try again
                with self._lock:
                    self._running, self._at = False, None
                    if not self._spawn_failed:
                        log.exception("sandbox probe thread did not start; keeping the last answer")
                    self._spawn_failed = True
                    return self._result
            with self._lock:
                self._spawn_failed = False
        with self._lock:
            return self._result

    def seed(self, result: str, now: float) -> None:
        """The answer of the check ddra-serve ran at start, so the probe does not run `docker info` again at once."""
        with self._lock:
            self._result, self._at = result, now

    def engine_down(self, configured: str, required: str | None, now: float) -> bool:
        """True while the last answer is any failure: the engine unreachable or refusing TLS, and also a state that
        refuses a start (TLS files not readable, no socket access, no runtime) if it appears while the service runs.
        A new run would only fail then, so the drain loop starts none. "not checked yet" and "off" count as up."""
        return self.result(configured, required, now) not in (health.OK, NOT_CHECKED, "off")

    def _refresh(self, configured: str, required: str) -> None:
        try:
            self._check(configured, required)
            found = health.OK
        except runtime_check.SandboxEngineTLSError:
            found = TLS_FAILED
        except runtime_check.SandboxEngineUnreachableError:
            found = UNREACHABLE
        except runtime_check.SandboxRuntimeError as exc:
            found = exc.health or f"runtime {required} not available"
        except Exception:  # never let the probe thread die silently with the flag set
            found = f"runtime {required} not checked (error)"
        with self._lock:
            self._result, self._running = found, False


def _database(state: OpsState) -> tuple[bool, bool | None]:
    """(database answers, lock held: None when not asked)."""
    try:
        with connect(state.database_url, connect_timeout=CONNECT_TIMEOUT_S) as conn:
            conn.execute(f"SET statement_timeout = {STATEMENT_TIMEOUT_MS}")
            conn.execute("SELECT 1")
            if state.lock is None:
                return True, False
            row = conn.execute(instance_lock.HELD_SQL, (state.lock.backend_pid, instance_lock.LOCK_NAME)).fetchone()
            return True, bool(row and row[0])
    except psycopg.Error:
        return False, None


def inputs(state: OpsState, sandbox: SandboxCache, *, now: Callable[[], float] = time.monotonic) -> health.Inputs:
    database_ok, lock_held = _database(state)
    t = now()
    return health.Inputs(
        database_ok=database_ok,
        lock_held=lock_held,
        drain_age_s=state.drain_age_s(t),
        drain_interval_s=state.drain_interval_s,
        poll_age_s=state.poll_age_s(t),
        poll_interval_s=state.poll_interval_s,
        sandbox=sandbox.result(state.sandbox_runtime, state.require_sandbox_runtime, t),
    )
