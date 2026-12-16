"""post_once under the advisory lock: two processes racing on one run post exactly one proposal."""

import threading
import time

import httpx
import psycopg
import pytest

from ddra.approval.proposal import post_once, render
from ddra.github.client import GitHubClient
from ddra.storage.db import Conn
from tests.fakes import FakeGitHub
from tests.fakes.wire import API

pytestmark = pytest.mark.integration
REPO, RUN, BOT = "acme/widget", "ddra:v1:acme/widget:1:abc", "ddra-app[bot]"
SHA = "a" * 64
INSTANCE = "0123456789abcdef"


def _url(conn: Conn) -> str:
    i = conn.info
    return f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"


def test_two_racing_posters_produce_one_comment(conn: Conn) -> None:
    fake = FakeGitHub()
    fake.seed_pr(REPO)

    def slow_reads(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/comments"):
            time.sleep(0.2)  # widen the find-then-post window: without the lock both threads find nothing
        return fake.handle(request)

    body = render(RUN, SHA, "", instance=INSTANCE)
    start = threading.Barrier(2)
    ids: list[int] = []

    def poster() -> None:
        gh = GitHubClient(httpx.Client(transport=httpx.MockTransport(slow_reads), base_url=API))
        with psycopg.connect(_url(conn)) as lock_conn:
            start.wait()
            ids.append(post_once(gh, REPO, 1, RUN, SHA, body, author=BOT, instance=INSTANCE, lock_conn=lock_conn))

    threads = [threading.Thread(target=poster) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len(ids) == 2
    assert ids[0] == ids[1]
    assert len(fake.journal.writes_of("comment")) == 1
