"""The GitHub probe (app/github_probe.py): silent while there is contact, one small read after 15 minutes without."""

import logging

import httpx
import pytest

from ddra.app.github_probe import QUIET_S, TICK_S, Clients, GitHubProbe
from ddra.core.config import Settings
from ddra.core.outside_calls import Calls
from ddra.github import call_record
from ddra.github.client import GitHubClient


class World:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, repos: tuple[str, ...] = ("o/a", "o/b")) -> None:
        self.now = 1000.0
        self.calls = Calls(clock=lambda: self.now)
        monkeypatch.setattr(call_record, "GITHUB", self.calls)
        self.asked: list[str] = []
        self.answer = httpx.Response(200, json={})
        self.made = 0
        self.probe = GitHubProbe(repos, self._clients, calls=self.calls, clock=lambda: self.now)
        self.calls.contact()

    def _clients(self) -> Clients:
        self.made += 1
        client = GitHubClient(httpx.Client(transport=httpx.MockTransport(self._handle)))
        return lambda _repo: client

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request.url.path)
        return self.answer

    def ticks(self, seconds: float) -> None:
        for _ in range(int(seconds // TICK_S)):
            self.now += TICK_S
            self.probe.probe_once()


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


def test_an_idle_service_asks_every_15_minutes_and_stays_young(world: World) -> None:
    world.ticks(4 * 3600)
    assert len(world.asked) == 4 * 4
    assert (world.calls.age_s() or 0.0) <= QUIET_S


def test_a_busy_service_makes_no_probe(world: World) -> None:
    for _ in range(60):
        world.calls.contact()
        world.ticks(600)
    assert world.asked == []
    assert world.made == 0  # and needs no App key for it


def test_a_refused_app_ages_and_is_logged_once(world: World, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    world.answer = httpx.Response(401, json={"message": "Bad credentials"})
    world.ticks(3 * 3600)
    assert world.calls.age_s() == 3 * 3600
    assert world.calls.failures()["auth"] == len(world.asked) > 100
    assert [r.levelname for r in caplog.records if r.name == "ddra.app.github_probe"] == ["WARNING"]
    world.answer = httpx.Response(200, json={})
    world.ticks(TICK_S)
    assert world.calls.age_s() == 0.0
    assert "GitHub answers again" in caplog.messages


def test_one_repo_that_is_gone_is_no_outage(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404 if request.url.path == "/repos/o/a" else 200, json={})

    monkeypatch.setattr(world, "_handle", handle)
    world.ticks(6 * 3600)
    assert (world.calls.age_s() or 0.0) <= QUIET_S


def test_a_rate_limit_is_waited_out(world: World) -> None:
    world.answer = httpx.Response(429, headers={"retry-after": "1800"})
    world.ticks(QUIET_S)
    assert len(world.asked) == 1
    world.ticks(1740)
    assert len(world.asked) == 1
    world.ticks(TICK_S)
    assert len(world.asked) == 2


def test_a_key_that_cannot_be_read_does_not_end_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(monkeypatch)

    def broken() -> Clients:
        raise FileNotFoundError("app.pem")

    probe = GitHubProbe(("o/a",), broken, calls=world.calls, clock=lambda: world.now)
    world.now += QUIET_S
    probe.probe_once()
    probe.probe_once()
    assert world.calls.age_s() == QUIET_S


def test_the_alert_limit_leaves_room_for_the_probe_and_a_rate_limit() -> None:
    with pytest.raises(ValueError, match="alert_github_h"):
        Settings(_env_file=None, alert_github_h=1.0)  # type: ignore[call-arg]
    assert Settings(_env_file=None).alert_github_h == 2.0  # type: ignore[call-arg]
