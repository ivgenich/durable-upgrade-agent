"""`ddra-setup-app <owner/repo>`: create the GitHub App from a manifest in two browser clicks.

It serves a one-button page on 127.0.0.1, GitHub creates the App and redirects back with a one-time code, and the
code is exchanged for the App's id, slug, private key and webhook secret. The key goes to ~/.config/ddra/app.pem
(mode 0600) and is never printed. The settings ddra-serve and ddra-live read (DDRA_GITHUB_APP_ID, _APP_SLUG,
_PRIVATE_KEY_PATH, DDRA_WEBHOOK_SECRET) go to ~/.config/ddra/ddra.env (mode 0600), which Settings loads; the secret is
never printed. Then install the App on that one repository only.

With `--webhook-url` (or DDRA_WEBHOOK_URL) the App gets its webhook and the events the service routes. Without
one, the App has no webhook: enough for ddra-live, which polls.

With `--status-check` the App also gets `checks: write`, and DDRA_STATUS_CHECK=true goes into ddra.env: ddra-serve then
shows each run's state as a check on its PR. Without the flag the App asks for `checks: read` as before.

The local server answers only requests whose Host header is exactly 127.0.0.1:<port>, so a web page that rebinds
its own DNS name to 127.0.0.1 cannot drive it. An existing app.pem is never overwritten: the check runs before the
browser opens, and if one appears meanwhile the new key stays in app.pem.new and its path is printed.
"""

import argparse
import html
import json
import os
import secrets
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlparse

import httpx

from ddra.core import version
from ddra.core.config import CONFIG_DIR, SETUP_ENV_FILE

PERMISSIONS = {
    "contents": "write",  # one commit on the PR branch
    # The proposal, hand-over and outcome comments: POST /issues/{pr}/comments and PATCH /issues/comments/{id}.
    # GitHub lists both under "Pull requests" (write) as well as "Issues" (permissions-required-for-github-apps).
    "pull_requests": "write",
    # Read only: GitHub sends issue_comment (the approval) only to an App with at least Issues read. No code path
    # writes an issue, so write would only let a stolen token edit, close or lock the repo's issues (R1-07).
    "issues": "read",
    "checks": "read",
    "statuses": "read",
    "metadata": "read",
    "actions": "read",
}
# Only with --status-check (DDRA_STATUS_CHECK): what it lets a stolen token do is in docs/THREAT_MODEL.md.
STATUS_CHECK = {"checks": "write"}


# What github/event_router.py routes. Each needs only a permission above (checks, issues, pull_requests, actions).
EVENTS = ["check_run", "check_suite", "issue_comment", "pull_request", "pull_request_review", "workflow_run"]


def manifest(
    repo: str, port: int, suffix: str, webhook_url: str | None = None, *, status_check: bool = False
) -> dict[str, object]:
    m: dict[str, object] = {
        "name": f"ddra-{repo.split('/')[1]}-{suffix}"[:34],
        "url": f"https://github.com/{repo}",
        "redirect_url": f"http://127.0.0.1:{port}/cb",
        "public": False,
        "default_permissions": PERMISSIONS | (STATUS_CHECK if status_check else {}),
    }
    if webhook_url:
        m["hook_attributes"] = {"url": webhook_url, "active": True}
        m["default_events"] = EVENTS
    return m


def settings_env(app: dict[str, object], key_path: Path, *, status_check: bool = False) -> str:
    """The ddra.env content for the created App. Holds the webhook secret: written 0600, never printed."""
    lines = [
        f"DDRA_GITHUB_APP_ID={app['id']}",
        f"DDRA_GITHUB_APP_SLUG={app['slug']}",
        f"DDRA_GITHUB_PRIVATE_KEY_PATH={key_path}",
    ]
    if app.get("webhook_secret"):
        lines.append(f"DDRA_WEBHOOK_SECRET={app['webhook_secret']}")
    if status_check:
        lines.append("DDRA_STATUS_CHECK=true")
    return "# Written by ddra-setup-app. Holds a secret: keep it 0600, never commit it.\n" + "\n".join(lines) + "\n"


class _Handler(BaseHTTPRequestHandler):
    page: ClassVar[bytes] = b""
    state: ClassVar[str] = ""
    code: ClassVar[str | None] = None
    host: ClassVar[str] = ""  # the only Host header accepted: 127.0.0.1:<port>

    def do_GET(self) -> None:
        if self.headers.get("Host") != self.host:
            self.send_response(421)  # misdirected: DNS rebinding, or a name other than 127.0.0.1
            self.end_headers()
            return
        url = urlparse(self.path)
        if url.path == "/cb":
            query = parse_qs(url.query)
            if query.get("state") == [self.state]:
                type(self).code = query.get("code", [None])[0]
            body = b"Done. You can close this tab and return to the terminal."
        else:
            body = self.page
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # quiet; the URL carries the one-time code
        return


def secure_dir(path: Path) -> None:
    """Create `path` if needed and make it 0700 even if it already existed."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)


def write_private(path: Path, data: str, *, exclusive: bool) -> None:
    """Write a 0600 file. `exclusive`: fail if it exists. Otherwise replace its content, fixing its mode first."""
    flags = os.O_WRONLY | os.O_CREAT | (os.O_EXCL if exclusive else os.O_TRUNC) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(data)


def save_key(config_dir: Path, pem: str) -> tuple[Path, bool]:
    """Save the key as app.pem without ever overwriting one. Returns (path, installed): if app.pem appeared since
    the check at start, the key stays at app.pem.new (or app.pem.new-<n>) and installed is False."""
    target = config_dir / "app.pem"
    staged = config_dir / "app.pem.new"
    n = 0
    while True:
        try:
            write_private(staged, pem, exclusive=True)
            break
        except FileExistsError:
            n += 1
            staged = config_dir / f"app.pem.new-{n}"
    try:
        os.link(staged, target)  # atomic, and fails if app.pem exists: never overwrites
    except FileExistsError:
        return staged, False
    staged.unlink()
    return target, True


def _created_app(code: str) -> dict[str, Any]:
    """The new App's id, slug, key and webhook secret. The error names no URL: it holds the one-time code."""
    try:
        resp = httpx.post(f"https://api.github.com/app-manifests/{code}/conversions", timeout=30)
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        why = f"HTTP {exc.response.status_code}" if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
        sys.exit(
            f"ddra-setup-app: GitHub did not give the new App's key ({why}). Nothing was saved. Delete the App"
            " on GitHub (Settings > Developer settings > GitHub Apps) and run this again."
        )
    return dict(resp.json())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ddra-setup-app", description=__doc__)
    version.add_flag(p)
    p.add_argument("repo", help="owner/repo the App is meant for")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument(
        "--webhook-url",
        default=os.environ.get("DDRA_WEBHOOK_URL"),
        help="public URL of ddra-serve's POST /webhooks/github (default: DDRA_WEBHOOK_URL; none: no webhook)",
    )
    p.add_argument(
        "--status-check",
        action="store_true",
        help="also ask for checks: write and turn on DDRA_STATUS_CHECK: the run's state as a check on its PR",
    )
    args = p.parse_args(argv)
    secure_dir(CONFIG_DIR)
    if (CONFIG_DIR / "app.pem").exists():
        sys.exit(f"{CONFIG_DIR / 'app.pem'} already exists; move it away first")

    state = secrets.token_hex(8)
    m = manifest(args.repo, args.port, secrets.token_hex(3), args.webhook_url, status_check=args.status_check)
    _Handler.state = state
    _Handler.host = f"127.0.0.1:{args.port}"
    _Handler.page = (
        f'<!DOCTYPE html><html><body><form method="post" '
        f'action="https://github.com/settings/apps/new?state={state}">'
        f'<input type="hidden" name="manifest" value="{html.escape(json.dumps(m))}">'
        f'<button type="submit">Create GitHub App {html.escape(str(m["name"]))}</button></form></body></html>'
    ).encode()
    server = HTTPServer(("127.0.0.1", args.port), _Handler)
    print(f"Opening http://127.0.0.1:{args.port}/ - click the button, then 'Create GitHub App' on GitHub.")
    webbrowser.open(f"http://127.0.0.1:{args.port}/")
    while _Handler.code is None:
        server.handle_request()
    server.server_close()

    app = _created_app(_Handler.code)
    secure_dir(CONFIG_DIR)
    pem, installed = save_key(CONFIG_DIR, app["pem"])
    info = {k: app[k] for k in ("id", "slug", "html_url")}
    write_private(CONFIG_DIR / "app.json", json.dumps(info, indent=2) + "\n", exclusive=False)
    write_private(SETUP_ENV_FILE, settings_env(app, pem, status_check=args.status_check), exclusive=False)
    if installed:
        print(f"Created {app['slug']} (id {app['id']}). Key saved to {pem}.")
    else:
        print(f"Created {app['slug']} (id {app['id']}). {CONFIG_DIR / 'app.pem'} appeared meanwhile and was kept;")
        print(f"the new key is at {pem}. Move it to app.pem yourself once you have checked which key you want.")
    print(f"Settings for ddra-serve and ddra-live written to {SETUP_ENV_FILE} (mode 0600; holds the webhook secret).")
    if not args.webhook_url:
        print("No webhook: fine for ddra-live. For ddra-serve, run this again with --webhook-url.")
    print(f"Now install it on {args.repo} ONLY: https://github.com/apps/{app['slug']}/installations/new")
    return 0


if __name__ == "__main__":
    sys.exit(main())
