"""GET /healthz and GET /metrics on the service's own HTTP server (127.0.0.1 by default, as the webhook endpoint).

Neither needs the webhook secret, and neither returns secrets, settings, repository names, run ids or error texts:
only check names with short fixed reasons, counts, ages and money totals. Each answer is kept for a short TTL and
refreshed by one caller at a time (app/single_flight.py); the reads run under a statement timeout. So callers in a
tight loop hold at most one worker thread and one connection per endpoint, and cannot starve webhook intake, which
uses the same thread pool. A Host header other than 127.0.0.1, localhost or [::1] (any port) gets 403: a web page
that rebinds its own name to 127.0.0.1 cannot read them. /metrics also takes the exact names in DDRA_METRICS_HOSTS
(app/host_check.py).
"""

from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from ddra.app import health, health_probe, metrics
from ddra.app.host_check import LOCAL_HOSTS, local_host_only, require
from ddra.app.metrics_text import CONTENT_TYPE, gauge, render
from ddra.app.ops_state import OpsState
from ddra.app.single_flight import SingleFlight
from ddra.core.outside_calls import AGE_FIELD
from ddra.offhost import status as offhost_status
from ddra.storage.db import connect

METRICS_TTL_S = 5.0
HEALTH_TTL_S = 1.0
CONNECT_TIMEOUT_S = 5

router = APIRouter()


class Ops:
    """The routes' view of the service; the app factory (ddra.app.main) builds one and overrides get_ops."""

    def __init__(self, state: OpsState, sandbox: health_probe.SandboxCache | None = None) -> None:
        self.state = state
        self.sandbox = sandbox or health_probe.SandboxCache()
        self.health_cache = SingleFlight(self._health, HEALTH_TTL_S)
        self.metrics_cache = SingleFlight(self._metrics_text, METRICS_TTL_S)

    def _health(self) -> tuple[bool, dict[str, object]]:
        found = health.checks(health_probe.inputs(self.state, self.sandbox))
        body = health.body(found)
        if self.state.backup_dir is not None:  # information only: never makes /healthz fail
            body |= offhost_status.safe_health_fields(self.state.backup_dir, self.state.offhost_max_age_h)
        if (age := self.state.github_contact_age_s()) is not None:  # too: a restart does not bring GitHub back
            body[AGE_FIELD] = round(age)
        return health.healthy(found), body

    def _metrics_text(self) -> str:
        found = metrics.from_process(self.state)
        try:
            with connect(self.state.database_url, connect_timeout=CONNECT_TIMEOUT_S) as conn:
                conn.execute(f"SET statement_timeout = {health_probe.STATEMENT_TIMEOUT_MS}")
                found = metrics.from_database(conn, self.state) + found
            up = 1.0
        except psycopg.Error:  # the database is down or slow: still serve the process's own numbers
            up = 0.0
        found.append(gauge("ddra_database_up", "1 if the last metrics read reached the database.", up))
        if self.state.backup_dir is not None:
            found += offhost_status.safe_metrics(self.state.backup_dir)
        return render(found)


def get_ops() -> Ops:
    raise NotImplementedError  # replaced by the app factory


def metrics_host_only(request: Request, ops: Annotated[Ops, Depends(get_ops)]) -> None:
    """A loopback name, or one the operator listed for a scraper. For /metrics alone: no other route uses it."""
    require(request, LOCAL_HOSTS | ops.state.metrics_hosts)


BUSY = {"status": "busy", "failing": [], "checks": {}}
NO_STORE = {"Cache-Control": "no-store"}


@router.get("/healthz", dependencies=[Depends(local_host_only)])
async def healthz(ops: Annotated[Ops, Depends(get_ops)]) -> JSONResponse:
    found = await run_in_threadpool(ops.health_cache.get)
    if found is None:  # no fresh answer: the initial check, or a slow one, is still running
        return JSONResponse(BUSY, status_code=503, headers=NO_STORE)
    ok, body = found
    return JSONResponse(body, status_code=200 if ok else 503, headers=NO_STORE)


@router.get("/metrics", dependencies=[Depends(metrics_host_only)])
async def metrics_endpoint(ops: Annotated[Ops, Depends(get_ops)]) -> Response:
    text = await run_in_threadpool(ops.metrics_cache.get)
    if text is None:  # no fresh answer: the initial read, or a slow one, is still running
        return Response("busy\n", status_code=503, media_type="text/plain", headers=NO_STORE)
    return Response(text, media_type=CONTENT_TYPE, headers=NO_STORE)
