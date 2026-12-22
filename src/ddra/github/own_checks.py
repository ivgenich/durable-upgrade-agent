"""Telling our own App's check runs and check suites from CI, by the App's id.

GitHub puts the App that made a check on every check run and check suite (`app.id`). The name is not used: another
App or a workflow job may use the same one. A check that names no App is treated as CI.
"""

from typing import Any


def is_own(check: dict[str, Any], own_app: int | None) -> bool:
    """`check`: a check run or a check suite as REST or a webhook gives it. `own_app` None: no App known, so no."""
    app = check.get("app")
    return own_app is not None and isinstance(app, dict) and app.get("id") == own_app


def is_own_event(event: str, payload: dict[str, Any], own_app: int | None) -> bool:
    """A check_run or check_suite delivery about our own App's check."""
    if event not in ("check_run", "check_suite"):
        return False
    body = payload.get(event) or {}
    return is_own(body, own_app) or is_own(body.get("check_suite") or {}, own_app)
