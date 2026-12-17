"""The GitHub writes a person makes in the scenarios, through the `gh` CLI: comments, close and reopen, a file on
main. As the owner (gh's own login), or as a second account whose token file DDRA_E2E_SECOND_TOKEN_FILE names.

The argv builders are pure (unit-tested). `Gh.run` passes a second account's token to gh in GH_TOKEN only; it is
never printed, logged or stored. Each write returns what GitHub answered (ids and times), for the evidence.
"""

import base64
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.live_e2e.toolenv import gh_as, tool_env

SECOND_TOKEN_ENV = "DDRA_E2E_SECOND_TOKEN_FILE"  # noqa: S105  # the variable's name, not a token


def comment_argv(repo: str, pr: int, body: str) -> list[str]:
    return ["gh", "api", "-X", "POST", f"repos/{repo}/issues/{pr}/comments", "-f", f"body={body}"]


def state_argv(repo: str, pr: int, state: str) -> list[str]:
    if state not in ("open", "closed"):
        raise ValueError(state)
    return ["gh", "api", "-X", "PATCH", f"repos/{repo}/pulls/{pr}", "-f", f"state={state}"]


def reset_ref_argv(repo: str, branch: str, sha: str) -> list[str]:
    """Force the branch ref to `sha` (the lane's Dependabot-only head): drops what earlier scenarios pushed."""
    if not branch.startswith("dependabot/"):
        raise ValueError(f"only a Dependabot branch is ever reset, not {branch!r}")
    return ["gh", "api", "-X", "PATCH", f"repos/{repo}/git/refs/heads/{branch}", "-f", f"sha={sha}", "-F", "force=true"]


def get_file_argv(repo: str, path: str, ref: str = "main") -> list[str]:
    return ["gh", "api", f"repos/{repo}/contents/{path}?ref={ref}"]


def put_file_argv(repo: str, path: str, content: str, sha: str, message: str, branch: str = "main") -> list[str]:
    b64 = base64.b64encode(content.encode()).decode()
    return [
        "gh",
        "api",
        "-X",
        "PUT",
        f"repos/{repo}/contents/{path}",
        "-f",
        f"message={message}",
        "-f",
        f"content={b64}",
        "-f",
        f"sha={sha}",
        "-f",
        f"branch={branch}",
    ]


def whoami_argv() -> list[str]:
    return ["gh", "api", "user", "--jq", ".login"]


def permission_argv(repo: str, login: str) -> list[str]:
    return ["gh", "api", f"repos/{repo}/collaborators/{login}/permission", "--jq", ".permission"]


def second_token_file() -> Path | None:
    """The second account's token file, when DDRA_E2E_SECOND_TOKEN_FILE names an existing file."""
    name = os.environ.get(SECOND_TOKEN_ENV, "").strip()
    return Path(name).expanduser() if name and Path(name).expanduser().is_file() else None


@dataclass(frozen=True)
class Gh:
    token_file: Path | None = None  # None: gh's own login (the owner)

    def run(self, argv: list[str]) -> str:
        # An allowlisted environment: no database URL, no key, no token of the shell's. GH_TOKEN only for the
        # second account, from its file.
        env = tool_env() if self.token_file is None else gh_as(self.token_file.read_text().strip())
        done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=120, check=False)
        if done.returncode != 0:  # gh's error text names the API error; it never holds the token
            raise RuntimeError(f"{' '.join(argv[:5])}: exit {done.returncode}: {done.stderr.strip()[:300]}")
        return done.stdout

    def comment(self, repo: str, pr: int, body: str) -> dict[str, Any]:
        out = json.loads(self.run(comment_argv(repo, pr, body)))
        return {"comment_id": out["id"], "created_at": out["created_at"], "login": out["user"]["login"]}

    def set_state(self, repo: str, pr: int, state: str) -> None:
        self.run(state_argv(repo, pr, state))

    def reset_ref(self, repo: str, branch: str, sha: str) -> None:
        self.run(reset_ref_argv(repo, branch, sha))

    def get_file(self, repo: str, path: str) -> tuple[str, str]:
        """(text, blob sha) of a file on main."""
        out = json.loads(self.run(get_file_argv(repo, path)))
        return base64.b64decode(out["content"]).decode(), str(out["sha"])

    def put_file(self, repo: str, path: str, content: str, sha: str, message: str) -> str:
        """Write one file on main as one commit; return the commit sha."""
        out = json.loads(self.run(put_file_argv(repo, path, content, sha, message)))
        return str(out["commit"]["sha"])

    def login(self) -> str:
        return self.run(whoami_argv()).strip()

    def permission(self, repo: str, login: str) -> str:
        return self.run(permission_argv(repo, login)).strip()
