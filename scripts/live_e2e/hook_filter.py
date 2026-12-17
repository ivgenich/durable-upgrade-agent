"""A local webhook filter between the smee forwarder and the service: only the lane's PR gets through.

Every Dependabot PR on a scratch repo would start a run in the scenario's service (and, with the real model, spend
money), so an event passes only when it comes from the lane's repo. Then pull-request events pass only for a head
branch with the lane's prefix, and comment events only for the lane's PR number. CI events of the lane's repo
pass: they never start a run, they only wake one by its head sha. An event with no repo (ping) is dropped. The
body and the GitHub headers are forwarded unchanged, so the service still checks the signature; the filter holds
no secret.
Dropped deliveries are logged (event, delivery id, why), never their payload.
"""

import json
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx

PR_EVENTS = frozenset({"pull_request", "pull_request_review", "pull_request_review_comment"})
FORWARDED = ("Content-Type", "User-Agent", "X-GitHub-Event", "X-GitHub-Delivery", "X-Hub-Signature-256")


@dataclass
class Allow:
    repo: str = ""  # owner/name; empty lets nothing through
    branch_has: str = ""
    prs: set[int] = field(default_factory=set)


def passes(event: str, payload: dict[str, Any], allow: Allow) -> tuple[bool, str]:
    """(forward it, why). Pure."""
    repo = str((payload.get("repository") or {}).get("full_name", ""))
    if not allow.repo or repo != allow.repo:
        return False, f"repo {repo or '(none)'}"
    if event in PR_EVENTS:
        ref = str(((payload.get("pull_request") or {}).get("head") or {}).get("ref", ""))
        ok = bool(allow.branch_has) and allow.branch_has in ref
        return ok, f"branch {ref}"
    if event == "issue_comment":
        number = (payload.get("issue") or {}).get("number")
        return number in allow.prs, f"comment on #{number}"
    return True, event


class _Handler(BaseHTTPRequestHandler):
    server: FilterServer

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        event = self.headers.get("X-GitHub-Event", "")
        try:
            payload = json.loads(body or b"{}")
        except ValueError:
            payload = {}
        ok, why = passes(event, payload if isinstance(payload, dict) else {}, self.server.allow)
        if not ok:
            self.server.note(event, self.headers.get("X-GitHub-Delivery", ""), f"dropped: {why}")
            self._reply(202)
            return
        headers = {k: v for k in FORWARDED if (v := self.headers.get(k)) is not None}
        try:
            resp = httpx.post(self.server.target, content=body, headers=headers, timeout=30)
            self._reply(resp.status_code)
        except httpx.HTTPError as e:  # the service is down (a restart): GitHub's delivery is lost, as without us
            delivery = self.headers.get("X-GitHub-Delivery", "")
            self.server.note(event, delivery, f"service unreachable: {type(e).__name__}")
            self._reply(502)

    def _reply(self, code: int) -> None:
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        return


class FilterServer(ThreadingHTTPServer):
    def __init__(self, port: int, target: str, log: Path) -> None:
        super().__init__(("127.0.0.1", port), _Handler)
        self.target = target
        self.allow = Allow()
        self.log = log
        self._lock = threading.Lock()

    def note(self, event: str, delivery: str, what: str) -> None:
        with self._lock, self.log.open("a") as f:
            f.write(json.dumps({"event": event, "delivery": delivery, "what": what}) + "\n")


def start(port: int, target: str, log: Path) -> FilterServer:
    """Serve in a daemon thread; the caller sets `.allow` per scenario and calls `.shutdown()` at the end."""
    server = FilterServer(port, target, log)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
