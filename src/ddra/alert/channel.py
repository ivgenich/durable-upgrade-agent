"""Where alerts go on Linux: a command, a webhook, or both. Nothing else is sent anywhere.

- DDRA_ALERT_COMMAND: run without a shell (split like a shell line), the alert text on stdin and the title in
  DDRA_ALERT_TITLE. For example `mail -s ddra-alert ops@example.org`, or a script of your own.
- DDRA_ALERT_WEBHOOK_URL: POST `{"text": ...}` as JSON (the shape Slack and Mattermost incoming webhooks read).
  The URL is a secret: it is never printed; keep it in a root-only env file.

`send` returns False when a configured channel failed, or when none is configured.
"""

import os
import shlex
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import httpx

TIMEOUT_S = 30.0
TITLE = "ddra alert"

Run = Callable[[list[str], bytes, Mapping[str, str]], int]  # argv, stdin, extra env -> exit code
Post = Callable[[str, dict[str, str]], int]  # url, JSON body -> HTTP status


def run_command(argv: list[str], stdin: bytes, extra_env: Mapping[str, str]) -> int:
    try:
        done = subprocess.run(  # noqa: S603 - argv from the operator's own setting, never through a shell
            argv, input=stdin, env={**os.environ, **extra_env}, capture_output=True, timeout=TIMEOUT_S, check=False
        )
    except OSError, subprocess.TimeoutExpired:
        return -1
    return done.returncode


def post_json(url: str, body: dict[str, str]) -> int:
    try:
        return httpx.post(url, json=body, timeout=TIMEOUT_S, follow_redirects=False).status_code
    except httpx.HTTPError:
        return -1


def _line(text: str) -> bytes:
    """The alert text as one line on stdin, ending in a newline, so tools that read lines (mail, a log file) keep
    alerts apart."""
    return (text.rstrip("\n") + "\n").encode()


@dataclass(frozen=True)
class Channel:
    command: str = ""
    webhook_url: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Channel:
        return cls(env.get("DDRA_ALERT_COMMAND", "").strip(), env.get("DDRA_ALERT_WEBHOOK_URL", "").strip())

    @property
    def configured(self) -> bool:
        return bool(self.command or self.webhook_url)

    def describe(self) -> str:
        """Which channels are set, never the URL itself."""
        parts = [f"command {shlex.split(self.command)[0]}"] if self.command else []
        return ", ".join([*parts, *(["webhook"] if self.webhook_url else [])]) or "none"

    def send(self, text: str, *, title: str = TITLE, run: Run = run_command, post: Post = post_json) -> bool:
        if not self.configured:
            return False
        ok = True
        if self.command:
            ok = run(shlex.split(self.command), _line(text), {"DDRA_ALERT_TITLE": title}) == 0 and ok
        if self.webhook_url:
            ok = 200 <= post(self.webhook_url, {"text": f"{title}: {text}"}) < 300 and ok
        return ok
