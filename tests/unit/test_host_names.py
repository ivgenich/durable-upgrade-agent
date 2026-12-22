"""Exact host names (core/host_names.py): what DDRA_METRICS_HOSTS takes and refuses, and the name in a Host header."""

import pytest
from pydantic import ValidationError

from ddra.core import host_names, settings_error
from ddra.core.config import Settings


def _settings(value: str) -> Settings:
    return Settings(_env_file=None, metrics_hosts=value)  # type: ignore[call-arg]


def test_the_default_adds_no_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DDRA_METRICS_HOSTS", raising=False)
    assert Settings(_env_file=None).metrics_host_names == frozenset()  # type: ignore[call-arg]


def test_exact_names_are_taken_in_any_case_and_blanks_dropped() -> None:
    s = _settings(" DDRA, ddra_service-1,metrics.internal.example ,, 10.0.0.5,[FD00:0::1]")
    assert s.metrics_host_names == {"ddra", "ddra_service-1", "metrics.internal.example", "10.0.0.5", "[fd00::1]"}


@pytest.mark.parametrize(
    ("entry", "why"),
    [
        ("*", "wildcard"),
        ("*.example.com", "wildcard"),
        ("ddr?", "wildcard"),
        (".example.com", "suffixes are not matched"),
        ("ddra.", "suffixes are not matched"),
        ("ddra:8000", "has a port"),
        ("fd00::1", "without brackets"),
        ("[fd00::1]:8000", "not an IPv6 address"),
        ("[10.0.0.5]", "not an IPv6 address"),
        ("[fe80::1%eth0]", "not an IPv6 address"),
        ("[::]", "not an IPv6 address"),
        ("0.0.0.0", "not an IPv4 address"),  # noqa: S104 - refused, not bound
        ("10.0.0.256", "not an IPv4 address"),
        ("http://ddra", "URL"),
        ("ddra/metrics", "URL"),
        ("a b", "not a host name"),
        ("a..b", "not a host name"),
        ("-ddra", "not a host name"),
        ("user@ddra", "not a host name"),
        ("d\u0501ra", "not a host name"),
        ("a" * 64, "not a host name"),
    ],
)
def test_a_bad_entry_stops_the_start_naming_the_setting_and_the_entry(entry: str, why: str) -> None:
    with pytest.raises(ValidationError) as failed:
        _settings(f"ddra,{entry}")
    message = str(failed.value)
    assert "DDRA_METRICS_HOSTS" in message
    assert repr(entry) in message
    assert why in message
    assert settings_error.line(failed.value).count("DDRA_METRICS_HOSTS") == 1


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ("ddra", "ddra"),
        ("DDRA:8000", "ddra"),
        ("ddra:", "ddra"),
        ("ddra.:8000", "ddra."),  # another name: a trailing dot is not dropped
        ("[FD00::1]:8000", "[fd00::1]"),
        ("[::1]", "[::1]"),
        ("[fd00:0:0::0001]:8000", "[fd00::1]"),
        ("[1.2.3.4]", None),
        ("[fd00::1::2]", None),
        (" ddra\t", "ddra"),
        ("ddra\xa0", None),
        ("ddra\x85", None),
        ("[::1].evil.example", None),
        ("[::1]evil", None),
        ("ddra:8000:9", None),
        ("ddra:evil", None),
        ("::1", None),
        ("ddra evil", None),
        ("", None),
    ],
)
def test_the_name_in_a_host_header(header: str, name: str | None) -> None:
    assert host_names.of_header(header) == name
