"""The repo settings, as the service loads them (core/repo_settings_file.from_settings): the allowlist, the listed
spelling against GitHub's, the push policy and the approvers in effect."""

import os

from ddra.admin.doctor.facts import Facts
from ddra.admin.doctor.result import Line, fail, ok, warn
from ddra.github.errors import GitHubError

NOT_LOADED = "run doctor as the service's own user, with its settings; fix what the message names"
AS_ROOT = (
    "doctor runs as root, or as a user that can write the settings file: the loader refuses that, as it would for"
    " the service. Run it as the service's own user (sudo -u <that user> ddra-admin doctor ...)"
)


def settings_hint(error: str, euid: int | None = None) -> str:
    """Root (or the file's owner) running doctor gets a false refusal from the loader's ownership checks."""
    uid = os.geteuid() if euid is None else euid
    if uid == 0 or "owned by" in error or "can write" in error or "writable" in error:
        return AS_ROOT
    return NOT_LOADED


def listed_spelling(f: Facts) -> str | None:
    """The repo as the settings write it (DDRA_REPOS or the file), matched as the service matches: ignoring case."""
    if f.policy is None:
        return None
    wanted = f.name.lower()
    return next((n for n in f.policy.names if n.lower() == wanted), None)


def allowlist(f: Facts) -> Line:
    if f.policy is None:
        return fail("allowlist", f"the repo settings did not load: {f.policy_error}", settings_hint(f.policy_error))
    if f.policy.allows(f.name):
        return ok("allowlist", f"listed in {f.policy.source} as {listed_spelling(f)}")
    return fail(
        "allowlist",
        f"not listed in {f.policy.source}: deliveries start no run (ignore_not_allowed), waiting runs stay parked",
        f"list {f.name} in {f.policy.source}, then restart the service (it reads the list at start)",
    )


def allowlist_case(f: Facts) -> Line:
    """Info only: the service matches names ignoring case and works under GitHub's spelling (event_router,
    poller), so a listed spelling in another case still gets runs."""
    spelled = listed_spelling(f)
    if spelled is None:
        return ok("allowlist_case", "nothing to compare: the repo is not listed")
    if f.repository is None:
        return warn("allowlist_case", "GitHub's spelling not read", "fix the `repo_access` line above")
    if spelled == f.name:
        return ok("allowlist_case", f"listed exactly as GitHub spells it: {f.name}")
    return ok("allowlist_case", f"listed as {spelled}; served under GitHub's spelling {f.name}")


def push_policy(f: Facts) -> Line:
    service = f.settings.push_policy
    if f.policy is None:
        return warn("push_policy", "not checked: the repo settings did not load", "fix the `allowlist` line above")
    effective = f.policy.push_policy(f.name, service)
    entry = f.policy.repos.get(f.name.lower())
    asked = entry.push_policy if entry is not None else None
    if asked is None:
        return ok("push_policy", f"{effective}: the repo is not listed")
    if asked != effective:
        return ok("push_policy", f"{effective}: the repo asks {asked}, DDRA_PUSH_POLICY={service} narrows it")
    return ok("push_policy", f"{effective} (repo {asked}, DDRA_PUSH_POLICY={service})")


def approvers(f: Facts) -> Line:
    if f.policy is None:
        return warn("approvers", "not checked: the repo settings did not load", "fix the `allowlist` line above")
    ids = f.policy.approvers(f.name)
    if ids is not None and not ids:
        return warn("approvers", "nobody may approve while the repo is not listed", "fix the `allowlist` line above")
    entry = f.policy.repos[f.name.lower()]
    if entry.approvers is None:
        return ok("approvers", "any user with write access may approve (no approvers list)")
    if f.installation is None:  # no repo token can be made: GitHub's 404 would read as "no such GitHub user"
        return warn("approvers", "not checked: no installation", "fix the `installed` line above")
    good: list[str] = []
    bad: list[str] = []
    try:
        for a in entry.approvers:
            user = f.reader.user(f.name, a.id)
            login = str(user.get("login")) if user else None
            if login is None:
                bad.append(f"{a.login} (id {a.id}): no such GitHub user")
            elif not f.reader.can_write(f.name, login):
                bad.append(f"{a.login} (id {a.id}, now @{login}): no write access")
            elif login.lower() != a.login.lower():
                good.append(f"{a.login} (id {a.id}, now @{login})")
            else:
                good.append(a.login)
    except GitHubError as exc:
        return warn("approvers", f"not read from GitHub: {exc}", "run doctor again")
    if not good:
        return fail(
            "approvers",
            f"no listed approver can approve: {'; '.join(bad)}. Every proposal ends approval_timeout",
            "list a user with write access (by numeric id: gh api users/<login> --jq .id), then restart",
        )
    if bad:
        return warn("approvers", f"can approve: {', '.join(good)}; cannot: {'; '.join(bad)}", "fix or drop them")
    return ok("approvers", f"only these may approve: {', '.join(good)}")
