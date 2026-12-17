"""GET /healthz and GET /metrics on the service's own HTTP server (127.0.0.1 by default, as the webhook endpoint).

Neither needs the webhook secret, and neither returns secrets, settings, repository names, run ids or error texts:
only check names with short fixed reasons, counts, ages and money totals. Each request opens at most one short
database connection on a worker thread. /metrics output is kept for METRICS_TTL_S, so a caller that asks in a
tight loop costs the database one set of reads per TTL.
"""

import threading
import time
from collections.abc import Callable
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from ddra.app import health, health_probe, metrics
from ddra.app.metrics_text import CONTENT_TYPE, gauge, render
from ddra.app.ops_state import OpsState
from ddra.storage.db import connect

METRICS_TTL_S = 5.0
CONNECT_TIMEOUT_S = 5

router = APIRouter()


class Ops:
    """The routes' view of the service; the app factory (ddra.app.main) builds one and overrides get_ops."""

    def __init__(self, state: OpsState, sandbox: health_probe.SandboxCache | None = None) -> None:
        self.state = state
        self.sandbox = sandbox or health_probe.SandboxCache()
        self._cached: tuple[float, str] | None = None
        self._lock = threading.Lock()

    def health(self) -> tuple[bool, dict[str, object]]:
        found = health.checks(health_probe.inputs(self.state, self.sandbox))
        return health.healthy(found), health.body(found)

    def metrics_text(self, now: Callable[[], float] = time.monotonic) -> str:
        with self._lock:
            t = now()
            if self._cached is not None and t - self._cached[0] < METRICS_TTL_S:
                return self._cached[1]
            found = metrics.from_process(self.state)
            try:
                with connect(self.state.database_url, connect_timeout=CONNECT_TIMEOUT_S) as conn:
                    found = metrics.from_database(conn, self.state) + found
                up = 1.0
            except psycopg.Error:  # the database is down: still serve the process's own numbers
                up = 0.0
            found.append(gauge("ddra_database_up", "1 if the last metrics read reached the database.", up))
            text = render(found)
            self._cached = (t, text)
            return text


def get_ops() -> Ops:
    raise NotImplementedError  # replaced by the app factory


@router.get("/healthz")
async def healthz(ops: Annotated[Ops, Depends(get_ops)]) -> JSONResponse:
    ok, body = await run_in_threadpool(ops.health)
    return JSONResponse(body, status_code=200 if ok else 503, headers={"Cache-Control": "no-store"})


@router.get("/metrics")
async def metrics_endpoint(ops: Annotated[Ops, Depends(get_ops)]) -> Response:
    text = await run_in_threadpool(ops.metrics_text)
    return Response(text, media_type=CONTENT_TYPE, headers={"Cache-Control": "no-store"})
