"""DDRA_METRICS_HOSTS on the running app: which Host reads which route. The extra names open /metrics only."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ddra.app.main import create_app
from ddra.core.config import Settings
from ddra.storage.db import Conn
from tests.app.test_service import SECRET, StubEngine
from tests.helpers import db_url

pytestmark = pytest.mark.integration

LISTED = ["ddra", "ddra:8000", "ddra:9999", "DDRA:8000", "10.0.0.5:8000", "[fd00::1]:8000"]
LOOPBACK = ["127.0.0.1:8000", "localhost", "[::1]:8000"]
REFUSED = [
    "evil.example",  # a page that rebinds its own name
    "ddra.evil.example",
    "evil-ddra",
    "evil.ddra",
    "ddra.",
    "ddra.:8000",
    "ddra@evil.example",
    "ddra:8000:9",
    "ddra,evil.example",
    "10.0.0.50",
    "[fd00::2]:8000",
    "[::1].evil.example",
    "*",
    "",
]


def _client(conn: Conn, hosts: str) -> TestClient:
    cfg = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db_url(conn),
        webhook_secret=SecretStr(SECRET),
        webhook_catch_up_s=0,
        metrics_hosts=hosts,
    )
    app = create_app(cfg, engine=StubEngine(), sweeper=lambda _c: None)
    return TestClient(app, base_url="http://127.0.0.1:8000")


@pytest.fixture
def client(conn: Conn) -> Iterator[TestClient]:
    with _client(conn, "ddra,10.0.0.5,[fd00::1]") as c:
        yield c


def test_a_listed_host_reads_metrics_and_not_healthz(client: TestClient) -> None:
    for host in LISTED:
        assert client.get("/metrics", headers={"host": host}).status_code == 200, host
        assert client.get("/healthz", headers={"host": host}).status_code == 403, host


def test_the_loopback_names_still_read_both(client: TestClient) -> None:
    for host in LOOPBACK:
        for path in ("/metrics", "/healthz"):
            assert client.get(path, headers={"host": host}).status_code == 200, (host, path)


def test_any_other_host_is_refused_on_both(client: TestClient) -> None:
    for host in REFUSED:
        for path in ("/metrics", "/healthz"):
            r = client.get(path, headers={"host": host})
            assert r.status_code == 403, (host, path)
            assert "ddra_" not in r.text


def test_forwarded_headers_neither_open_nor_close_the_route(client: TestClient) -> None:
    for name in ("X-Forwarded-Host", "Forwarded", "X-Host", "X-Original-Host"):
        value = "host=ddra" if name == "Forwarded" else "ddra"
        assert client.get("/metrics", headers={"host": "evil.example", name: value}).status_code == 403, name
        assert client.get("/metrics", headers={"host": "ddra", name: "evil.example"}).status_code == 200, name


@pytest.mark.parametrize("hosts", [("ddra", "evil.example"), ("evil.example", "ddra"), ("127.0.0.1", "127.0.0.1")])
def test_two_host_headers_are_refused(client: TestClient, hosts: tuple[str, str]) -> None:
    for path in ("/metrics", "/healthz"):
        assert client.get(path, headers=[("host", h) for h in hosts]).status_code == 403


def test_without_the_setting_no_extra_name_is_answered(conn: Conn) -> None:
    with _client(conn, "") as c:
        for host in LISTED:
            assert c.get("/metrics", headers={"host": host}).status_code == 403, host
        assert c.get("/metrics").status_code == 200


def test_metrics_takes_no_write_and_a_listed_host_gets_no_webhook_past_the_signature(client: TestClient) -> None:
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        assert client.request(method, "/metrics", headers={"host": "ddra"}).status_code == 405
    unsigned = {"X-GitHub-Event": "ping", "X-GitHub-Delivery": "d-1", "X-Hub-Signature-256": "sha256=00"}
    r = client.post("/webhooks/github", content=b"{}", headers={"host": "ddra", **unsigned})
    assert r.status_code == 401
