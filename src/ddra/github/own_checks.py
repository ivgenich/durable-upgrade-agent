"""Telling the service's own status check (status_check/) from CI.

A check run is ours when our App made it AND it has the status check's exact name. The App's id alone is not enough:
an operator may reuse an App that also posts CI, and that CI must count. The name alone is not enough either: another
App or a workflow job may use the same one. A check that names no App is treated as CI.

A check suite has no name. It groups all the checks of one App on a commit, so a suite is told by the App's id only.
This is used for webhooks and polled events alone, never to read the CI result. With a shared App, a run then hears of
that App's CI from its `check_run` deliveries or from its own regular poll.
"""

from typing import Any

NAME = "ddra repair run"  # the status check's name on GitHub


def by_app(check: dict[str, Any], own_app: int | None) -> bool:
    """`check`: a check run or a check suite as REST or a webhook gives it. `own_app` None: no App known, so no."""
    app = check.get("app")
    return own_app is not None and isinstance(app, dict) and app.get("id") == own_app


def is_own(run: dict[str, Any], own_app: int | None) -> bool:
    """`run`: a check run as REST or a webhook gives it."""
    return by_app(run, own_app) and run.get("name") == NAME


def is_own_event(event: str, payload: dict[str, Any], own_app: int | None) -> bool:
    """A check_run delivery about our status check, or a check_suite delivery about our App's suite."""
    body = payload.get(event) or {}
    if event == "check_run":
        return is_own(body, own_app)
    return event == "check_suite" and by_app(body, own_app)
