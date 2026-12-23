"""The environment of each process the matrix starts, from ~/.config/ddra (as scripts/live_checks_bc.sh reads it).

Secrets (the webhook secret, the database URL, the Anthropic key) go only into the service's environment. The
forwarder gets none of them, and `shown` prints an environment with every secret replaced by `<set>`, so a
dry run or a log line never holds one. On Linux the sandbox runs under gVisor and the service refuses to start
without it (docs/LINUX.md).
"""

import json
import os
import platform
from dataclasses import dataclass
from pathlib import Path

from scripts.live_e2e import toolenv
from scripts.live_e2e.lanes import LANES
from scripts.live_e2e.scenarios import Scenario

CFG = Path.home() / ".config" / "ddra"
SECRET_KEYS = frozenset({"DDRA_WEBHOOK_SECRET", "DDRA_DATABASE_URL", "ANTHROPIC_API_KEY"})
FROM_CONFIG = frozenset({"DDRA_GITHUB_APP_ID", "DDRA_GITHUB_APP_SLUG"})  # read from app.json: never printed either
# Never inherited by the service. GH_TOKEN and GITHUB_TOKEN: the service acts as the App only.
_DROP = frozenset(
    {"ANTHROPIC_API_KEY", "DDRA_SECRETS", "DDRA_FAILPOINT", "DDRA_DATABASE_URL_BASE", "DDRA_WEBHOOK_SECRET"}
    | {"GH_TOKEN", "GITHUB_TOKEN"}
)


def host() -> str:
    """mac or linux; the matrix runs on these two only."""
    system = platform.system()
    if system == "Darwin":
        return "mac"
    if system == "Linux":
        return "linux"
    raise SystemExit(f"the matrix runs on macOS or Linux, not {system}")


@dataclass(frozen=True)
class App:
    """The App's id and slug (not secret), and where its key, webhook secret and smee URL live (paths only)."""

    app_id: str
    slug: str
    key_path: Path
    secret_path: Path
    smee_path: Path

    @classmethod
    def load(cls, cfg: Path = CFG) -> App:
        data = json.loads((cfg / "app.json").read_text())
        return cls(str(data["id"]), str(data["slug"]), cfg / "app.pem", cfg / "webhook_secret", cfg / "smee_url")

    @classmethod
    def placeholder(cls) -> App:
        """For a dry run on a machine without the App's files."""
        return cls("<app id>", "<app slug>", CFG / "app.pem", CFG / "webhook_secret", CFG / "smee_url")

    @property
    def bot(self) -> str:
        return f"{self.slug}[bot]"


def service_env(
    app: App,
    scenario: Scenario,
    *,
    database_url: str,
    budget_usd: float,
    work_dir: Path,
    phase: str,
    failpoint: str = "",
    api_key: str | None = None,
    on_host: str = "mac",
    read_secret: bool = True,
) -> dict[str, str]:
    # No DDRA_ setting is inherited from the shell (a DDRA_MODEL there would change the pre-registered model).
    env = {k: v for k, v in os.environ.items() if k not in _DROP and not k.startswith("DDRA_")}
    env.update(
        DDRA_SECRETS="env",
        DDRA_INGEST="webhook",
        # The allowlist (required since step 5): the lane's repo only. The catch-up stays off, so nothing is listed.
        DDRA_REPOS=LANES[scenario.lane].repo if scenario.lane in LANES else "",
        DDRA_WEBHOOK_CATCH_UP_S="0",  # the catch-up lists every PR of the repo: it would start runs the filter stops
        DDRA_GITHUB_APP_ID=app.app_id,
        DDRA_GITHUB_APP_SLUG=app.slug,
        DDRA_GITHUB_PRIVATE_KEY_PATH=str(app.key_path),
        DDRA_WEBHOOK_SECRET=app.secret_path.read_text().strip() if read_secret else "<secret>",
        DDRA_DATABASE_URL=database_url,
        DDRA_PUSH_POLICY=scenario.push_policy,
        DDRA_AUTO_RULE=scenario.auto_rule,
        DDRA_BUDGET_USD_PER_RUN=f"{budget_usd:g}",
        DDRA_BUDGET_USD_PER_DAY=f"{budget_usd:g}",
        DDRA_WORK_DIR=str(work_dir),
        DDRA_BC_PHASE=phase,  # scripts/live_bc/reqlog: names each request-log and model-log line
    )
    # The two settings taken from the shell: off unless asked.
    if os.environ.get("DDRA_E2E_STATUS_CHECK") == "true":
        env["DDRA_STATUS_CHECK"] = "true"
    if key := os.environ.get("DDRA_E2E_ATTEST_KEY"):  # a throwaway key's file: approved pushes get a signed record
        env["DDRA_ATTEST_KEY_PATH"] = key
    if failpoint:
        env["DDRA_FAILPOINT"] = failpoint
    if scenario.real and api_key:
        env["ANTHROPIC_API_KEY"] = api_key
    if on_host == "linux":
        env.update(DDRA_SANDBOX_RUNTIME="runsc", DDRA_REQUIRE_SANDBOX_RUNTIME="runsc")
    return env


def forwarder_env() -> dict[str, str]:
    """The smee forwarder needs no secret, no database URL and no key: PATH, HOME and npm/node variables only."""
    return toolenv.forwarder_env()


def shown(env: dict[str, str]) -> dict[str, str]:
    """The DDRA_ part of an environment, fit to print: secrets replaced by `<set>`, app.json's values by
    `<from app.json>`."""
    keep = {k: v for k, v in env.items() if k.startswith("DDRA_") or k == "ANTHROPIC_API_KEY"}
    hidden = {k: "<set>" for k in keep if k in SECRET_KEYS} | {k: "<from app.json>" for k in keep if k in FROM_CONFIG}
    return {k: hidden.get(k, v) for k, v in sorted(keep.items())}
