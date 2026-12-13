"""A span per durable step, written to the run's JSONL file (ddra.core.tracing) when the step body actually runs.

Put @traced directly under @DBOS.step(): DBOS skips the whole body - and so the span - for a step that already
completed, which is what keeps a replay after a kill from writing its completed steps' spans again.

The span's run is the one the workflow bound with bind_run (pr_run, and repair_round for its own steps, since DBOS
may recover the round before its parent); without one, the DBOS workflow id. Files go to Runtime.trace_dir, by
default <work_dir>/traces (outside the per-run work folder, which every ending deletes). Tracing never fails a step.
"""

import functools
import logging
from collections.abc import Callable
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from dbos import DBOS

from ddra.core.tracing import Tracer
from ddra.workflows import runtime

log = logging.getLogger(__name__)

_run: ContextVar[str | None] = ContextVar("ddra_trace_run", default=None)
_attrs: ContextVar[dict[str, Any] | None] = ContextVar("ddra_trace_attrs", default=None)


def bind_run(run_id: str) -> None:
    """Called at the top of a workflow body (it runs again on every replay, so recovery rebinds it)."""
    _run.set(run_id)


def annotate(**attrs: Any) -> None:
    """Add small result attributes (ids, counts, costs, tokens; never content) to the current step's span."""
    current = _attrs.get()
    if current is not None:
        current.update(attrs)


def trace_dir() -> Path:
    rt = runtime.current()
    return rt.trace_dir if rt.trace_dir is not None else rt.work_dir / "traces"


def _tracer() -> Tracer | None:
    try:
        run_id = _run.get() or DBOS.workflow_id
        return Tracer(trace_dir(), run_id) if run_id else None
    except Exception:  # no runtime configured, an unwritable folder: run the step untraced
        log.debug("step tracing off", exc_info=True)
        return None


def traced[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        tracer = _tracer()
        if tracer is None:
            return fn(*args, **kwargs)
        with tracer.span(fn.__name__, workflow_id=DBOS.workflow_id, function_id=DBOS.step_id) as extra:
            token = _attrs.set(extra)
            try:
                return fn(*args, **kwargs)
            finally:
                _attrs.reset(token)

    return wrapper
