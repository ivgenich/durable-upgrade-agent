"""The service as one process: intake (webhooks, or polling with DDRA_INGEST=poll), the inbox drain loop, the DBOS
workflows and a heartbeat row. In webhook mode a slower catch-up poll over the allowed repos runs too
(_poll_interval). Only repos on the allowlist (DDRA_REPO_SETTINGS or DDRA_REPOS) get runs, in both modes.
One instance per database: start-up takes the instance lock (app/instance_lock.py) before any work. /healthz and
/metrics (app/ops_routes.py) are served in both modes.

`uv run ddra-serve`, or `uvicorn --factory ddra.app.main:create_app`. Importing this module reads no settings:
the app is built by the factory when the server starts, and a missing setting fails there with one clear error.
`uvicorn ddra.app.main:app` still works (the module attribute is built on first access). Tests call create_app()
with a stub engine.
"""

import asyncio
import logging
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from functools import partial
from typing import Any

from fastapi import FastAPI

from ddra.app import attest_loop, cap_gate, instance_lock, ops_routes, sandbox_start, status_check_loop, webhooks
from ddra.app.db_wait import wait_for_postgres
from ddra.app.drainer import Drainer
from ddra.app.engine import DBOSEngine, Engine
from ddra.app.github_probe import GitHubProbe
from ddra.app.heartbeat import Heartbeat
from ddra.app.ops_state import OpsState
from ddra.app.poller import Clients, Poller
from ddra.app.run_cleanup import remove_run_leftovers
from ddra.app.runtime_factory import app_key, build_runtime
from ddra.app.start_failure import PlainStartFailure
from ddra.core import hard_exit, keychain, repo_settings_file, setting_names
from ddra.core.config import Settings, require_service
from ddra.core.repo_settings import RepoPolicy
from ddra.github.app_clients import repo_clients
from ddra.offhost import status as offhost_status
from ddra.pricing import start_check
from ddra.sandbox import check_limits, docker_host
from ddra.sandbox.sweep import sweep
from ddra.storage import inbox
from ddra.storage.db import Conn, connect
from ddra.storage.migrate import migrate
from ddra.workflows.dbos_setup import APPLICATION_VERSION
from ddra.workflows.runtime import Runtime

log = logging.getLogger(__name__)


WEBHOOK_CONNECT_TIMEOUT_S = 10


def _inbox_store(database_url: str) -> webhooks.Store:
    """Store one verified delivery on its own short connection; the endpoint calls it only after the signature
    check, so an unsigned request never opens a connection."""

    def store(delivery_id: str, event: str, payload: dict[str, Any]) -> bool:
        with connect(database_url, connect_timeout=WEBHOOK_CONNECT_TIMEOUT_S) as conn:
            return inbox.store(conn, delivery_id=delivery_id, event=event, payload=payload)

    return store


def app_github_clients(cfg: Settings) -> Clients:
    """The poller's GitHub access: the App's installation token per repo, as the runs use."""
    assert cfg.github_app_id is not None
    return repo_clients(cfg.github_app_id, app_key(cfg), cfg.github_api_url)


def _poll_interval(cfg: Settings, repos: tuple[str, ...]) -> float | None:
    """Seconds between poll passes, or None for no poller. Poll mode: DDRA_POLL_S. Webhook mode: the catch-up
    (DDRA_WEBHOOK_CATCH_UP_S) over the allowed repos, which lists GitHub as poll mode does. GitHub does not redeliver a
    failed delivery by itself, so without it a lost `opened`/`synchronize` meant no run for that head (R3-09). A
    delivery that arrives both ways is safe: the inbox and the processor never start a second run for a head that
    has one, and a wake-up only makes the run read GitHub again."""
    if cfg.ingest == "poll":
        return cfg.poll_s
    if cfg.webhook_catch_up_s <= 0:
        return None
    if not repos:
        log.warning("webhook catch-up is off: no repo is allowed, so a lost run-starting delivery is not retried")
        return None
    return cfg.webhook_catch_up_s


def create_app(
    settings: Settings | None = None,
    *,
    runtime_factory: Callable[[Settings, RepoPolicy], Runtime] = build_runtime,
    engine: Engine | None = None,
    drain_interval_s: float = 5.0,
    sweeper: Callable[[Conn], object] = sweep,
    poll_clients: Callable[[Settings], Clients] = app_github_clients,
    on_lock_lost: Callable[[str], None] = hard_exit.die,
    lock_watch_s: float = instance_lock.WATCH_S,
) -> FastAPI:
    if settings is None:
        setting_names.check()  # a misspelled DDRA_ name stops the start instead of being ignored
    cfg = keychain.apply(settings or Settings())  # DDRA_SECRETS=keychain: the secrets from the macOS Keychain
    check_limits.configure(
        work_bytes=cfg.check_work_bytes,
        max_concurrent=cfg.max_concurrent_checks,
        max_installs=cfg.max_concurrent_installs,
    )
    docker_host.configure(start_s=cfg.docker_start_s, runtime=cfg.sandbox_runtime)
    sandbox = sandbox_start.check(cfg.sandbox_runtime, cfg.require_sandbox_runtime)  # refuses a wrong setting
    if engine is None:
        require_service(cfg)  # the production engine: fail now, before the server binds, naming what is missing
        start_check.check(cfg.model)  # reads the price file only, never the API: an outage must not stop a start
    attest = attest_loop.build(cfg)  # None unless DDRA_ATTEST_KEY_PATH is set; a bad key file stops the start here
    # The allowlist and per-repo settings (DDRA_REPO_SETTINGS, else DDRA_REPOS): a bad file stops the start here.
    policy = repo_settings_file.from_settings(cfg)
    log.info("%d repos allowed (%s); any other repo is ignored", len(policy.names), policy.source)

    def engine_down() -> bool:
        return sandbox.engine_down(cfg.sandbox_runtime, cfg.require_sandbox_runtime, time.monotonic())

    def with_engine_check(c: Settings) -> Runtime:  # a superseded run starts no successor while the engine is down
        return replace(runtime_factory(c, policy), engine_down=engine_down)

    eng = engine or DBOSEngine(cfg, with_engine_check)  # the file read once, above
    drainer = Drainer(
        cfg.database_url,
        eng,
        drain_interval_s,
        cleanup=partial(remove_run_leftovers, root=cfg.runs_dir),
        held=engine_down,
        allowed=policy.allows,
        bots_for=policy.update_bots,
        max_active=cfg.active_runs_limit,
        own_app=cfg.github_app_id if cfg.status_check else None,
        cap_gate=cap_gate.build(cfg, policy),
    )
    log.info("at most %d runs do work at once (DDRA_MAX_ACTIVE_RUNS)", cfg.active_runs_limit)
    poller = None
    interval_s = _poll_interval(cfg, policy.names)
    if interval_s is not None:
        poller = Poller(
            cfg.database_url,
            policy.names,
            poll_clients(cfg),
            interval_s=interval_s,
            nudge=lambda: drainer.nudge(),
            start_max_age_h=cfg.poll_start_max_age_h,
            bots_for=policy.update_bots,
        )
    # The run's state as a check on its PR: off unless DDRA_STATUS_CHECK=true. Its own loop, and its own clients.
    checks = None
    if cfg.status_check:
        checks = status_check_loop.StatusCheckLoop(status_check_loop.build(cfg, poll_clients(cfg), policy.allows))
    probe = GitHubProbe(policy.names, lambda: poll_clients(cfg)) if policy.names else None
    beats = Heartbeat(cfg.database_url, version=APPLICATION_VERSION, ingest=cfg.ingest)
    ops = OpsState(
        cfg.database_url,
        drainer,
        drain_interval_s,
        poller=poller,
        poll_interval_s=interval_s,
        sandbox_runtime=cfg.sandbox_runtime,
        require_sandbox_runtime=cfg.require_sandbox_runtime,
        daily_cap_usd=cfg.budget_usd_per_day,
        settings_self_owned=cfg.repo_settings is not None and cfg.repo_settings_self_owned,
        backup_dir=offhost_status.backup_dir_from(os.environ),
        offhost_max_age_h=cfg.backup_copy_max_age_h,
        metrics_hosts=cfg.metrics_host_names,
        watches_github=probe is not None,
    )

    @asynccontextmanager
    async def single_instance(app: FastAPI) -> AsyncIterator[None]:
        """Take the instance lock before any work (app/instance_lock.py); a second instance fails here."""
        await asyncio.to_thread(wait_for_postgres, cfg.database_url)  # down: wait; misconfigured: fail now
        ops.lock = await asyncio.to_thread(instance_lock.acquire_when_reachable, cfg.database_url)
        ops.lock.watch(interval_s=lock_watch_s, on_lost=on_lock_lost)
        try:
            async with lifespan(app):
                yield
        finally:
            ops.lock.release()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        with connect(cfg.database_url) as conn:
            migrate(conn)  # numbered migrations under an advisory lock (storage/migrate.py)
            try:
                sweeper(conn)  # dead runs' Docker leftovers; never a run still in flight
            except Exception as exc:  # Docker Desktop not running on a Mac: start anyway, Docker starts on demand
                conn.rollback()
                log.warning("Docker leftover sweep skipped (%s); it runs again at the next start", exc)
        eng.launch()
        try:
            # DBOS refuses its sync admin calls on a running event loop: run the first pass on a worker thread,
            # as the periodic passes do.
            await asyncio.to_thread(drainer.resume_active)
            drainer.start()
            await asyncio.to_thread(beats.beat, started=True)  # first: it records the first start poll mode reads
            beats.start()
            if poller is not None:
                await poller.catch_up()  # everything still open on GitHub, before the first wait
                drainer.nudge()
                poller.start()
            if checks is not None:
                checks.start()
            if attest is not None:
                attest.start()
            if probe is not None:
                probe.start()
            yield
        finally:
            await beats.stop()
            if probe is not None:
                await probe.stop()
            if attest is not None:
                await attest.stop()
            if checks is not None:
                await checks.stop()
            if poller is not None:
                await poller.stop()
            await drainer.stop()
            eng.shutdown()

    # No /docs, /redoc or /openapi.json: nobody needs them here, and behind a proxy they would tell anyone the routes.
    app = FastAPI(
        title="durable-upgrade-agent", lifespan=single_instance, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.add_middleware(PlainStartFailure)
    app.include_router(ops_routes.router)  # /healthz and /metrics, in both ingest modes
    if cfg.ingest == "webhook":  # poll mode serves no endpoint GitHub could reach
        app.include_router(webhooks.router)
    app.dependency_overrides[webhooks.get_settings] = lambda: cfg
    store = _inbox_store(cfg.database_url)
    app.dependency_overrides[webhooks.get_store] = lambda: store
    app.dependency_overrides[webhooks.get_nudge] = lambda: drainer.nudge
    served = ops_routes.Ops(ops, sandbox)
    app.dependency_overrides[ops_routes.get_ops] = lambda: served
    app.state.drainer = drainer
    app.state.ops = ops
    app.state.poller = poller
    return app


def __getattr__(name: str) -> FastAPI:
    """`ddra.app.main:app` for plain `uvicorn ddra.app.main:app`: built on first access, never at import."""
    if name == "app":
        return create_app()
    raise AttributeError(name)
