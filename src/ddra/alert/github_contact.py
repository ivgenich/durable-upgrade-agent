"""An alert when the service has had no contact with GitHub for hours: GitHub or the network down, or the App's key
revoked, the App suspended or uninstalled. /healthz stays 200 then, because a restart does not help, so the age in its
body is read instead. The service asks GitHub itself when it is idle (app/github_probe.py), so a quiet day is no alert.

No age in the body: an older service, or one with no repo listed. That is no alert.
"""

from ddra.core.outside_calls import AGE_FIELD
from ddra.mac.alerts import Alert


def check(body: object, after_h: float) -> Alert | None:
    age = body.get(AGE_FIELD) if isinstance(body, dict) else None
    if isinstance(age, bool) or not isinstance(age, int | float) or age <= after_h * 3600:
        return None
    return Alert(
        "github:contact",
        f"ddra: no contact with GitHub for over {after_h:g} h. Check the network, githubstatus.com, and that the"
        " App is installed on the listed repos and its key is valid. The service log has the error.",
    )
