"""The webhook service as one process: HTTP intake, inbox drain loop and the DBOS workflows.

`uv run ddra-serve`, or `uvicorn --factory ddra.app.main:create_app`. Importing this module reads no settings:
the app is built by the factory when the server starts, and a missing setting fails there with one clear error.
`uvicorn ddra.app.main:app` still works (the module attribute is built on first access). Tests call create_app()
with a stub engine.
"""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from ddra.app import webhooks
from ddra.app.drainer import Drainer
from ddra.app.engine import DBOSEngine, Engine
from ddra.app.runtime_factory import build_runtime
from ddra.core.config import Settings, require_service
from ddra.sandbox import check_limits
from ddra.sandbox.sweep import sweep
from ddra.storage.db import Conn, apply_schema, connect
from ddra.workflows.runtime import Runtime


def _conn_dependency(database_url: str) -> Callable[[], Iterator[Conn]]:
    def get_conn() -> Iterator[Conn]:
        with connect(database_url) as conn:
            yield conn

    return get_conn


def create_app(
    settings: Settings | None = None,
    *,
    runtime_factory: Callable[[Settings], Runtime] = build_runtime,
    engine: Engine | None = None,
    drain_interval_s: float = 5.0,
    sweeper: Callable[[Conn], object] = sweep,
) -> FastAPI:
    cfg = settings or Settings()
    check_limits.configure(work_bytes=cfg.check_work_bytes, max_concurrent=cfg.max_concurrent_checks)
    if engine is None:
        require_service(cfg)  # the production engine: fail now, before the server binds, naming what is missing
    eng = engine or DBOSEngine(cfg, runtime_factory)
    drainer = Drainer(cfg.database_url, eng, drain_interval_s)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        with connect(cfg.database_url) as conn:
            apply_schema(conn)
            sweeper(conn)  # dead runs' Docker leftovers; never a run still in flight
        eng.launch()
        try:
            # DBOS refuses its sync admin calls on a running event loop: run the first pass on a worker thread,
            # as the periodic passes do.
            await asyncio.to_thread(drainer.resume_active)
            drainer.start()
            yield
        finally:
            await drainer.stop()
            eng.shutdown()

    app = FastAPI(title="durable-upgrade-agent", lifespan=lifespan)
    app.include_router(webhooks.router)
    app.dependency_overrides[webhooks.get_settings] = lambda: cfg
    app.dependency_overrides[webhooks.get_conn] = _conn_dependency(cfg.database_url)
    app.dependency_overrides[webhooks.get_nudge] = lambda: drainer.nudge
    app.state.drainer = drainer
    return app


def __getattr__(name: str) -> FastAPI:
    """`ddra.app.main:app` for plain `uvicorn ddra.app.main:app`: built on first access, never at import."""
    if name == "app":
        return create_app()
    raise AttributeError(name)
