"""The repo settings, as the service loads them (core/repo_settings_file.from_settings): the allowlist, the listed
spelling against GitHub's, the push policy and the approvers in effect."""

from ddra.admin.doctor.facts import Facts
from ddra.admin.doctor.result import Line, fail, ok, warn
from ddra.github.errors import GitHubError

NOT_LOADED = "run doctor as the service's own user, with its settings; fix what the message names"


def listed_spelling(f: Facts) -> str | None:
    """The repo as the settings write it (DDRA_REPOS or the file), matched as the service matches: ignoring case."""
    if f.policy is None:
        return None
    wanted = f.name.lower()
    return next((n for n in f.policy.names if n.lower() == wanted), None)


def allowlist(f: Facts) -> Line:
    if f.policy is None:
        return fail("allowlist", f"the repo settings did not load: {f.policy_error}", NOT_LOADED)
    if f.policy.allows(f.name):
        return ok("allowlist", f"listed in {f.policy.source} as {listed_spelling(f)}")
    if f.policy.allows(f.repo):
        return fail(
            "allowlist",
            f"listed as {f.repo}, but GitHub calls it {f.name} now (renamed or moved); the service sees the new name",
            f"list it as {f.name} in {f.policy.source}, then restart the service",
        )
    return fail(
        "allowlist",
        f"not listed in {f.policy.source}: deliveries start no run (ignore_not_allowed), waiting runs stay parked",
        f"list {f.name} in {f.policy.source}, then restart the service (it reads the list at start)",
    )


def allowlist_case(f: Facts) -> Line:
    spelled = listed_spelling(f)
    if spelled is None:
        return ok("allowlist_case", "nothing to compare: the repo is not listed")
    if f.repository is None:
        return warn("allowlist_case", "GitHub's spelling not read", "fix the `repo_access` line above")
    if spelled == f.name:
        return ok("allowlist_case", f"listed exactly as GitHub spells it: {f.name}")
    why = f"listed as {spelled}, GitHub spells it {f.name}"
    fix = f"list it as {f.name} (letter case too), then restart the service"
    if f.settings.ingest == "poll":
        return fail(
            "allowlist_case",
            f"{why}: poll mode lists PRs under the listed spelling, and every bump PR then reads as a fork's"
            " (head branch is in a fork): no run",
            fix,
        )
    return warn(
        "allowlist_case",
        f"{why}: webhooks carry GitHub's spelling and pass, but the catch-up listing uses the listed one and its"
        " deliveries read as a fork's",
        fix,
    )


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
