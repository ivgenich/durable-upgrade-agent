"""What a failed cleanup leaves on GitHub or in Postgres, and the command that fixes it by hand.

Each line is printed loud (`NOT CLEANED: <what> — manual fix: <command>`) and kept in the scenario's record,
so a stopped run never leaves a changed main, a closed PR or a database behind without saying so.
"""

import sys
from typing import Any


def line(what: str, fix: str) -> str:
    return f"NOT CLEANED: {what} — manual fix: {fix}"


def cleanup(scenario_id: str, repo: str, pr: int, events: dict[str, Any]) -> str:
    """The note for a failed CLEANUPS step of scenario 04 (main restore) or 08 (PR reopen)."""
    if scenario_id == "04":
        commit = str((events.get("conflict_commit") or {}).get("commit") or "<the 'e2e matrix: conflict' commit>")
        fix = (
            f"git clone https://github.com/{repo}.git /tmp/restore && git -C /tmp/restore revert --no-edit {commit}"
            " && git -C /tmp/restore push origin HEAD:main"
        )
        return line(f"main of {repo} may still hold the conflict commit {commit[:12]}", fix)
    if scenario_id == "08":
        return closed_pr(repo, pr)
    return line(f"scenario {scenario_id} cleanup on {repo}", "see the scenario's record")


def closed_pr(repo: str, pr: int) -> str:
    fix = (
        f"gh pr reopen {pr} -R {repo}; if GitHub refuses, comment `@dependabot reopen` on it. Dependabot said on the"
        " close it won't notify you again about this release: if it stays quiet, comment `@dependabot unignore`"
        " with that dependency's name on the PR"
    )
    return line(f"{repo}#{pr} may still be closed", fix)


def database(name: str) -> str:
    fix = f'psql "$DDRA_DATABASE_URL_BASE/postgres" -c \'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)\''
    return line(f"database {name} was not dropped", fix)


def process(what: str, pid: int | None) -> str:
    return line(f"{what} may still run", f"kill {pid}" if pid else f"pgrep -fl {what!r} and kill it")


def say(text: str) -> None:
    print(f"\n!!! {text}\n", file=sys.stderr, flush=True)
