"""Where alerts go on Linux: a command, a webhook, or both. Nothing else is sent anywhere.

- DDRA_ALERT_COMMAND: run without a shell (split like a shell line), the alert text on stdin and the title in
  DDRA_ALERT_TITLE. For example `mail -s ddra-alert ops@example.org`, or a script of your own. The command does
  not get ddra's own settings (DDRA_*, ANTHROPIC_API_KEY): they hold the database password and the URLs below.
  The rest of the environment is passed on (PATH, HTTPS_PROXY, a CA bundle, a notifier's own settings).
- DDRA_ALERT_WEBHOOK_URL: POST `{"text": ...}` as JSON (the shape Slack and Mattermost incoming webhooks read).
  The URL is a secret: it is never printed; keep it in a root-only env file.

`problem()` says which setting cannot be used, before anything is sent. `send` returns False when a configured
channel failed, or when none is configured; `send_to` sends through one channel, so each is retried on its own.
Each send gives up after SEND_S (10 s) in all, so a pass with a few alerts ends well inside the unit's 120 s.
"""

import contextlib
import os
import shlex
import subprocess
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import httpx

from ddra.core import secret_files

SEND_S = 10.0  # one send, in all: connect, upload and answer, or the command's whole run
TITLE = "ddra alert"
COMMAND = "command"
WEBHOOK = "webhook"

Run = Callable[[list[str], bytes, Mapping[str, str]], int]  # argv, stdin, extra env -> exit code
Post = Callable[[str, dict[str, str]], int]  # url, JSON body -> HTTP status

# ddra's own secrets, and the files they are read from (core/secret_files.py); every DDRA_ name goes too.
_SECRETS = frozenset({*secret_files.NAMES, *(f"{name}_FILE" for name in secret_files.NAMES)})


def command_env(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment for the alert command: this one without ddra's own settings and secrets."""
    return {k: v for k, v in environ.items() if not k.startswith("DDRA_") and k not in _SECRETS}


def run_command(argv: list[str], stdin: bytes, extra_env: Mapping[str, str]) -> int:
    try:
        done = subprocess.run(  # noqa: S603 - argv from the operator's own setting, never through a shell
            argv,
            input=stdin,
            env={**command_env(os.environ), **extra_env},
            capture_output=True,
            timeout=SEND_S,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return -1
    return done.returncode


def post_json(url: str, body: dict[str, str], *, deadline_s: float = SEND_S) -> int:
    """The HTTP status, or -1 for no answer within `deadline_s` in all. httpx's own timeout is per phase (a server
    that answers one byte at a time never trips it), so the request runs in a daemon thread that is left behind."""
    status = [-1]

    def post() -> None:
        with contextlib.suppress(httpx.HTTPError, httpx.InvalidURL):
            status[0] = httpx.post(url, json=body, timeout=deadline_s, follow_redirects=False).status_code

    worker = threading.Thread(target=post, daemon=True)
    worker.start()
    worker.join(deadline_s)
    return status[0] if not worker.is_alive() else -1


def url_ok(url: str) -> bool:
    """An http(s) URL with a host. Checked before a pass, so a typo is reported, not sent into."""
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.host)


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

    @property
    def names(self) -> list[str]:
        """The channels that are set, in the order they are tried."""
        return [*([COMMAND] if self.command else []), *([WEBHOOK] if self.webhook_url else [])]

    def problem(self) -> str | None:
        """Why a set channel cannot be used, naming the setting, never the URL; None when both are usable."""
        if self.command:
            try:
                argv = shlex.split(self.command)
            except ValueError as exc:
                return f"bad DDRA_ALERT_COMMAND: cannot split it like a shell line ({exc})"
            if not argv:
                return "bad DDRA_ALERT_COMMAND: no command in it"
        if self.webhook_url and not url_ok(self.webhook_url):
            return "bad DDRA_ALERT_WEBHOOK_URL: not an http(s) URL with a host"
        return None

    def describe(self) -> str:
        """Which channels are set, never the URL itself."""
        parts = [f"command {shlex.split(self.command)[0]}"] if self.command else []
        return ", ".join([*parts, *(["webhook"] if self.webhook_url else [])]) or "none"

    def send_to(
        self, name: str, text: str, *, title: str = TITLE, run: Run = run_command, post: Post = post_json
    ) -> bool:
        """Send through one channel. A setting that cannot be used is a failed send, never an exception."""
        if name == COMMAND and self.command:
            try:
                argv = shlex.split(self.command)
            except ValueError:
                return False
            return bool(argv) and run(argv, _line(text), {"DDRA_ALERT_TITLE": title}) == 0
        if name == WEBHOOK and self.webhook_url:
            return 200 <= post(self.webhook_url, {"text": f"{title}: {text}"}) < 300
        return False

    def send(self, text: str, *, title: str = TITLE, run: Run = run_command, post: Post = post_json) -> bool:
        results = [self.send_to(n, text, title=title, run=run, post=post) for n in self.names]
        return bool(results) and all(results)
