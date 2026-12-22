"""The GitHub App: installed on the repo, its permissions and events, and the repo read with a repo-scoped token."""

from ddra.admin.doctor.facts import KEY_HINT, Facts
from ddra.admin.doctor.result import Line, fail, ok, warn
from ddra.github.client import MOVED_MARK
from ddra.live.setup_app import EVENTS, PERMISSIONS, STATUS_CHECK

LEVELS = {"read": 1, "write": 2, "admin": 3}
MOVED_FIX = "check and list the repo under its new name (GitHub shows it at the old URL)"


def installed(f: Facts) -> Line:
    if f.install_error:
        if MOVED_MARK in f.install_error:
            fix = MOVED_FIX
        elif KEY_HINT in f.install_error:
            fix = KEY_HINT
        else:
            fix = "check DDRA_GITHUB_APP_ID and the App key, then run doctor again"
        return fail("installed", f.install_error, fix)
    if f.installation is None:
        return fail(
            "installed",
            "the App is not installed on this repo (GitHub: no installation holds it)",
            "install the App on the repo: GitHub > Settings > Apps > the App > Configure > add the repo",
        )
    if f.installation.get("suspended_at"):
        return fail(
            "installed",
            f"the installation is suspended (since {f.installation['suspended_at']})",
            "unsuspend it: GitHub > Settings > Applications > Installed GitHub Apps > the App",
        )
    if f.account_id is None:
        return fail(
            "installed",
            "the installation names no account id: a run cannot tell whose daily cap it spends",
            "reinstall the App on the repo",
        )
    account = (f.installation.get("account") or {}).get("login", "?")
    return ok("installed", f"installation {f.installation.get('id')} of account {account} (id {f.account_id})")


def permissions(f: Facts) -> Line:
    if f.installation is None:
        return warn("permissions", "not checked: no installation", "fix the `installed` line above")
    have = f.installation.get("permissions") or {}
    missing = [
        f"{name}: {need} (has {have.get(name, 'none')})"
        for name, need in PERMISSIONS.items()
        if LEVELS.get(str(have.get(name)), 0) < LEVELS[need]
    ]
    if missing:
        return fail(
            "permissions",
            f"the installation lacks what the service needs: {'; '.join(missing)}",
            "edit the App's permissions (GitHub > Settings > Developer settings > the App), then accept them on"
            " the installation",
        )
    allowed = PERMISSIONS | (STATUS_CHECK if f.settings.status_check else {})  # `status_check` below asks for it
    extra = [
        f"{name}: {level}"
        for name, level in sorted(have.items())
        if LEVELS.get(str(level), 0) > LEVELS.get(allowed.get(name, ""), 0)
    ]
    if extra:
        return warn(
            "permissions",
            f"more than the service needs: {', '.join(extra)}",
            "drop them from the App: a stolen token could use them (docs/THREAT_MODEL.md)",
        )
    return ok("permissions", "as the service needs: " + ", ".join(f"{k}: {v}" for k, v in PERMISSIONS.items()))


def status_check(f: Facts) -> Line:
    """The optional check on the PR (DDRA_STATUS_CHECK). A missing permission is a WARN: runs go on without it."""
    if not f.settings.status_check:
        return ok("status_check", "off (DDRA_STATUS_CHECK): the run's state is not shown as a check on the PR")
    if f.installation is None:
        return warn("status_check", "not checked: no installation", "fix the `installed` line above")
    has = (f.installation.get("permissions") or {}).get("checks", "none")
    if has == "write":
        return ok("status_check", "on, and the installation has checks: write")
    return warn(
        "status_check",
        f"DDRA_STATUS_CHECK is on, but the installation has checks: {has}: runs go on, and no check is shown",
        "set the App's Checks permission to read and write (GitHub > Settings > Developer settings > the App), then"
        " accept it on the installation; or set DDRA_STATUS_CHECK=false",
    )


def events(f: Facts) -> Line:
    if f.settings.ingest == "poll":
        return ok("events", "poll mode: the service lists GitHub and reads no webhook")
    if f.installation is None:
        return warn("events", "not checked: no installation", "fix the `installed` line above")
    have = set(f.installation.get("events") or [])
    missing = [e for e in EVENTS if e not in have]
    if not missing:
        return ok("events", "subscribed to " + ", ".join(EVENTS))
    why = f"the App is not subscribed to {', '.join(missing)}: GitHub sends no such delivery"
    fix = "subscribe the App to them (GitHub > Settings > Developer settings > the App > Permissions & events)"
    if f.settings.webhook_catch_up_s > 0:
        every = f"{f.settings.webhook_catch_up_s:g} s, DDRA_WEBHOOK_CATCH_UP_S"
        return warn("events", why + f"; the catch-up listing still finds them, within {every}", fix)
    return fail("events", why + ", and the catch-up listing is off (DDRA_WEBHOOK_CATCH_UP_S=0)", fix)


def repo_access(f: Facts) -> Line:
    if f.installation is None:
        return warn("repo_access", "not checked: no installation", "fix the `installed` line above")
    if f.repository is None and MOVED_MARK in f.repo_error:
        return fail("repo_access", f.repo_error, MOVED_FIX)
    if f.repository is None:
        return fail(
            "repo_access",
            f"the repo-scoped token could not read the repo: {f.repo_error}",
            "check that the installation includes this repo (repository access: all, or this one selected)",
        )
    if f.repository.get("archived"):
        return fail("repo_access", f"{f.name} is archived: GitHub refuses every push", "unarchive it, or unlist it")
    branch = f.repository.get("default_branch")
    return ok("repo_access", f"{f.name} read with a token scoped to it; default branch {branch}")
