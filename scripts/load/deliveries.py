"""Signed `pull_request` `opened` deliveries, as GitHub sends them to the App's webhook URL, sent on a schedule."""

import json
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from scripts.load.fake import SeededPR
from tests.fakes.webhooks import sign


@dataclass(frozen=True)
class Sent:
    pr: str  # owner/name#number
    delivery_id: str
    sent_at: float  # wall clock, when the request started
    status: int | None  # None: no answer (the error says why)
    elapsed_s: float
    error: str | None = None
    repeat: bool = False  # a second send of the same delivery id (GitHub redelivers)


def _user(login: str) -> dict[str, Any]:
    return {"login": login, "id": abs(hash(login)) % 10**8, "type": "Bot" if login.endswith("[bot]") else "User"}


def opened(pr: SeededPR) -> tuple[str, bytes]:
    """(delivery id, body) of the `opened` delivery for one seeded PR (the shape tests/fakes/webhooks.py builds)."""
    owner, name = pr.repo.split("/")
    payload = {
        "action": "opened",
        "number": pr.number,
        "pull_request": {
            "number": pr.number,
            "state": "open",
            "user": _user(pr.author),
            "head": {"ref": pr.head_ref, "sha": pr.head_sha, "repo": {"full_name": pr.repo}},
            "base": {"ref": pr.base_ref, "sha": pr.base_sha, "repo": {"full_name": pr.repo}},
        },
        "repository": {"full_name": pr.repo, "name": name, "owner": _user(owner)},
        "installation": {"id": 1},
        "sender": _user(pr.author),
    }
    return str(uuid.uuid4()), json.dumps(payload, separators=(",", ":")).encode()


def schedule(count: int, window_s: float) -> list[float]:
    """Send offsets in seconds: evenly spread over the window (all at 0 when the window is 0)."""
    if count <= 1 or window_s <= 0:
        return [0.0] * count
    step = window_s / (count - 1)
    return [round(i * step, 3) for i in range(count)]


def burst(url: str, secret: str, prs: list[SeededPR], window_s: float, repeats: int = 0) -> list[Sent]:
    """Send one `opened` per PR on the schedule, each from its own thread so a slow answer does not delay the next.
    Then send the leading `repeats` deliveries again with the same delivery id (the inbox must store them once)."""
    bodies = [(pr, *opened(pr)) for pr in prs]
    sent: list[Sent] = []
    lock = threading.Lock()
    client = httpx.Client(timeout=30)

    def post(pr: SeededPR, delivery_id: str, body: bytes, repeat: bool) -> None:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "GitHub-Hookshot/load",
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": delivery_id,
            "X-Hub-Signature-256": sign(secret, body),
        }
        t0, c0 = time.time(), time.perf_counter()
        status, error = None, None
        try:
            status = client.post(f"{url}/webhooks/github", content=body, headers=headers).status_code
        except httpx.HTTPError as exc:
            error = f"{type(exc).__name__}: {exc}"
        with lock:
            sent.append(Sent(pr.key, delivery_id, t0, status, time.perf_counter() - c0, error, repeat))

    start = time.monotonic()
    threads: list[threading.Thread] = []
    for offset, (pr, delivery_id, body) in zip(schedule(len(bodies), window_s), bodies, strict=True):
        time.sleep(max(0.0, start + offset - time.monotonic()))
        t = threading.Thread(target=post, args=(pr, delivery_id, body, False))
        t.start()
        threads.append(t)
    for t in threads:
        t.join()
    for pr, delivery_id, body in bodies[:repeats]:
        post(pr, delivery_id, body, True)
    client.close()
    return sorted(sent, key=lambda s: s.sent_at)
