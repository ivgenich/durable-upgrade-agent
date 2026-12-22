"""Read-only checks before a live matrix run. Each problem is one plain line; any problem stops the run.

Tools (uv, gh logged in, node 20.18+ for the smee forwarder, Docker; gVisor and no running ddra-serve unit on
Linux), Postgres reachable through DDRA_DATABASE_URL_BASE, the App's files present (existence only; none is read
or printed except app.json's id and slug), the Anthropic key present exactly when a real-model scenario is
selected, each lane's repo one of the matrix's scratch repos (lanes.ALLOWED_REPOS) with the App installed and
the permissions the scenarios need, the second account (scenario 6) without write access, ports free, and no
other ddra service or smee forwarder running on this machine.

No other ddra service may use the same App or smee channel during the matrix: it would take the same webhooks
and start runs of its own. This machine is checked here. Another machine (the EC2 ddra-serve, say) cannot be
seen from here: the owner stops it by hand (docs/PREDICTIONS-e2e-matrix.md).
"""

import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any

import psycopg

from ddra.core.config import Settings
from scripts.live_bc import reads
from scripts.live_e2e import env, lanes, procs
from scripts.live_e2e.lanes import LANES
from scripts.live_e2e.owner import Gh, second_token_file
from scripts.live_e2e.scenarios import Scenario
from scripts.live_e2e.toolenv import tool_env

# What the runs do as the App: read and edit comments, push one commit, read checks and statuses.
NEEDED = {"contents": "write", "pull_requests": "write", "checks": "read", "statuses": "read", "metadata": "read"}
ISSUES_OK = ("read", "write")  # scripts/live_checks_bc.sh confirmed comments reach the run with Issues: read
NODE_MIN = (20, 18)
# Command lines of a ddra service or a webhook forwarder (pgrep -f patterns): any of them would take the App's
# webhooks from the same smee channel.
OTHER_SERVICES = ("ddra-serve", "ddra.app.serve", "scripts.live_e2e.service", "scripts.live_bc.service", "smee")


def _out(argv: list[str]) -> str | None:
    try:
        done = subprocess.run(argv, env=tool_env(), capture_output=True, text=True, timeout=60, check=False)
    except OSError:
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _node_ok(version: str | None) -> bool:
    if not version:
        return False
    major, minor = (int(x) for x in version.lstrip("v").split(".")[:2])
    return (major, minor) >= NODE_MIN and (major != 21)


def tools(on_host: str) -> list[str]:
    problems = [f"{t} is not on PATH" for t in ("uv", "gh", "npx", "docker") if shutil.which(t) is None]
    if _out(["gh", "api", "user", "--jq", ".login"]) is None:
        problems.append("gh is not logged in (gh auth login)")
    if not _node_ok(_out(["node", "--version"])):
        problems.append("node 20.18+ or 22+ is needed for smee-client 5.0.0")
    if _out(["docker", "info", "--format", "{{json .Runtimes}}"]) is None:
        problems.append("Docker is not running")
    if on_host == "linux":
        if '"runsc"' not in (_out(["docker", "info", "--format", "{{json .Runtimes}}"]) or ""):
            problems.append("Docker has no runsc runtime (docs/LINUX.md step 2)")
        if _out(["systemctl", "is-active", "ddra-serve"]) == "active":
            problems.append("the ddra-serve unit is running: stop it (sudo systemctl stop ddra-serve) for the matrix")
    return problems


def postgres() -> list[str]:
    try:
        psycopg.connect(procs.db_base() + "/postgres", connect_timeout=5).close()
    except SystemExit as e:
        return [str(e)]
    except psycopg.Error as e:
        return [f"Postgres is not reachable through DDRA_DATABASE_URL_BASE ({type(e).__name__})"]
    return []


def app_files(app_dir: Path = env.CFG) -> list[str]:
    names = ("app.json", "app.pem", "webhook_secret", "smee_url")
    return [f"{app_dir}/{n} is missing" for n in names if not (app_dir / n).is_file()]


def model_key(selected: list[Scenario], api_key: str | None) -> list[str]:
    real = [s.id for s in selected if s.real]
    if real and not api_key:
        return [f"scenarios {', '.join(real)} use the real model: export ANTHROPIC_API_KEY (read -rs)"]
    if not real and api_key:
        return ["ANTHROPIC_API_KEY is set but no selected scenario uses the real model: unset it"]
    return []


def installation(cfg: Settings, repo: str) -> tuple[dict[str, str], list[str]]:
    try:
        perms = reads.installation_permissions(cfg, repo)
    except Exception as e:  # 404: the App is not installed there, or the repo does not exist yet
        return {}, [f"the App is not installed on {repo} (or the repo does not exist): {type(e).__name__}"]
    needed = NEEDED | ({"checks": "write"} if perms.get("checks") == "write" else {})  # write includes read
    problems = [f"{repo}: the App has {k}={perms.get(k)!r}, needs {v}" for k, v in needed.items() if perms.get(k) != v]
    if perms.get("issues") not in ISSUES_OK:
        problems.append(f"{repo}: the App has issues={perms.get('issues')!r}, needs read")
    return perms, problems


def second_account(repo: str) -> tuple[str | None, str]:
    """(login, why not) for scenario 6: (None, reason) skips it."""
    token = second_token_file()
    if token is None:
        return None, "no second account: set DDRA_E2E_SECOND_TOKEN_FILE to a file holding its token"
    try:
        login = Gh(token).login()
        permission = Gh().permission(repo, login)
    except RuntimeError as e:
        return None, f"could not read the second account or its permission: {e}"
    if permission not in ("read", "none"):
        return None, f"the second account {login} has {permission} access on {repo}; it must have none"
    return login, ""


def other_services(pgrep_out: str | None = None) -> list[str]:
    """Another ddra service or forwarder on this machine. `pgrep_out` is for tests."""
    found = pgrep_out
    if found is None:
        found = "\n".join(_out(["pgrep", "-fl", pattern]) or "" for pattern in OTHER_SERVICES)
    lines = sorted({line.strip() for line in found.splitlines() if line.strip()})
    lines = [line for line in lines if "pgrep" not in line]
    return [
        f"another ddra service or forwarder is running here: stop it before the run ({line[:120]})" for line in lines
    ]


def repos(selected: list[Scenario]) -> list[str]:
    """Each selected lane's repo must be one of the scratch repos; a real project never is one."""
    problems = []
    if lanes.ALLOWED_REPOS & lanes.FORBIDDEN_REPOS:
        problems.append("the scratch-repo allowlist names a forbidden repo")
    for repo in sorted({LANES[s.lane].repo for s in selected if s.lane != "local"}):
        why = lanes.repo_refusal(repo)
        if why:
            problems.append(why)
    return problems


def ports_free(*ports: int) -> list[str]:
    problems = []
    for port in ports:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                problems.append(f"port {port} is in use")
    return problems


def check(selected: list[Scenario], cfg: Settings, api_key: str | None, on_host: str, port: int) -> dict[str, Any]:
    github = [s for s in selected if s.lane != "local"]
    problems = model_key(selected, api_key) + repos(selected)
    record: dict[str, Any] = {"host": on_host, "installations": {}}
    if github:
        problems += tools(on_host) + postgres() + app_files() + ports_free(port, port + 1) + other_services()
        for repo in sorted({LANES[s.lane].repo for s in github}):
            perms, found = installation(cfg, repo) if not app_files() else ({}, [])
            record["installations"][repo] = perms
            problems += found
    if any(s.needs_second_account for s in selected):
        login, why = second_account(LANES["py-pytest"].repo)
        record["second_account"] = {"login": login, "skip_reason": why}
    record["problems"] = problems
    return record
