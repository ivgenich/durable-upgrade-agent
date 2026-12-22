"""ddra-alert on the age of the last contact with GitHub: from the one /healthz answer, whatever its status."""

import pytest

from ddra.alert import healthz

URL = "http://127.0.0.1:8000/healthz"


def _keys(status: int, body: object) -> list[str]:
    asked: list[str] = []

    def get(url: str) -> tuple[int, object]:
        asked.append(url)
        return status, body

    found = healthz.alerts(URL, 2.0, get)
    assert asked == [URL]
    return [a.key for a in found]


def test_an_old_contact_is_an_alert_while_healthz_is_200() -> None:
    assert _keys(200, {"github_contact_age_s": 7201}) == ["github:contact"]


def test_both_alerts_come_from_one_answer() -> None:
    body = {"failing": ["drain_loop"], "github_contact_age_s": 90000}
    assert _keys(503, body) == ["healthz:drain_loop", "github:contact"]


@pytest.mark.parametrize(
    "body",
    [{"github_contact_age_s": 7200}, {}, {"github_contact_age_s": None}, {"github_contact_age_s": "x"}, None, []],
)
def test_a_young_or_missing_age_is_no_alert(body: object) -> None:
    assert _keys(200, body) == []


def test_no_answer_is_only_the_healthz_alert() -> None:
    assert [a.key for a in healthz.alerts("not a url", 2.0)] == ["healthz:unreachable"]
