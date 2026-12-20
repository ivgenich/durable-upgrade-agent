"""ddra-alert's host checks (sandbox TLS certificate expiry, backup age, free disk) and the dead-man ping."""

import os
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from ddra.alert import cli, deadman, host_checks
from ddra.core.config import Settings
from ddra.mac.alerts import Alert

NOW = datetime(2026, 12, 17, tzinfo=UTC)


def _cert(path: Path, days_left: int) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "stand-in")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(NOW - timedelta(days=30))
        .not_valid_after(NOW + timedelta(days=days_left))
        .sign(key, hashes.SHA256())
    )
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def test_a_certificate_near_expiry_is_an_alert_and_a_fresh_one_is_not(tmp_path: Path) -> None:
    _cert(tmp_path / "cert.pem", 10)
    _cert(tmp_path / "ca.pem", 300)
    found = host_checks.cert_alerts(str(tmp_path), now=NOW)
    assert found == [Alert("cert:cert.pem:2026-12-27", found[0].text)]
    assert "expires 2026-12-27 (10 days)" in found[0].text
    _cert(tmp_path / "cert.pem", 22)
    assert host_checks.cert_alerts(str(tmp_path), now=NOW) == []


def test_a_missing_certificate_is_an_alert(tmp_path: Path) -> None:
    _cert(tmp_path / "ca.pem", 300)
    assert [a.key for a in host_checks.cert_alerts(str(tmp_path), now=NOW)] == ["cert:cert.pem:unreadable"]


def test_backup_age(tmp_path: Path) -> None:
    now = 1_000_000.0
    none = host_checks.backup_alert(str(tmp_path), 30, now=now)
    assert none is not None
    assert none.key == "backup:none"
    dump = tmp_path / "ddra-1.dump"
    dump.write_bytes(b"x")
    os.utime(dump, (now - 3600, now - 3600))
    assert host_checks.backup_alert(str(tmp_path), 30, now=now) is None
    os.utime(dump, (now - 31 * 3600, now - 31 * 3600))
    old = host_checks.backup_alert(str(tmp_path), 30, now=now)
    assert old is not None
    assert old.text == "ddra: newest backup is 31 h old (limit 30 h)"


def test_disk_nearly_full_is_an_alert() -> None:
    sizes = {"/full": (100 * 2**20, 95 * 2**20, 5 * 2**20), "/ok": (100, 50, 50)}
    found = host_checks.disk_alerts(["/full", "/ok"], usage=lambda p: sizes[p])
    assert found == [Alert("disk:/full", "ddra: /full has 5% free (5 MiB)")]


def test_checks_are_off_without_their_settings() -> None:
    assert host_checks.check({}) == []


def test_the_dead_man_ping_runs_after_every_pass_and_its_failure_exits_1(tmp_path: Path) -> None:
    pinged: list[str] = []

    def ping(url: str) -> bool:
        pinged.append(url)
        return url.endswith("/ok")

    env = {"DDRA_ALERT_COMMAND": "true", "DDRA_ALERT_STATE": str(tmp_path / "s.json")}
    for url, code in (("https://deadman.example/ok", 0), ("https://deadman.example/down", 1)):
        out = StringIO()
        got = cli.main(["check"], env={**env, "DDRA_ALERT_HEARTBEAT_URL": url}, settings=Settings, out=out,
                       collect=lambda _s, _e: [], ping=ping)  # fmt: skip
        assert got == code
        assert "deadman.example" not in out.getvalue()
    assert pinged == ["https://deadman.example/ok", "https://deadman.example/down"]


def test_ping_counts_only_a_2xx() -> None:
    assert deadman.ping("u", get=lambda _u: 200)
    assert not deadman.ping("u", get=lambda _u: 500)
    assert not deadman.ping("u", get=lambda _u: -1)


def test_the_dead_man_ping_is_skipped_when_an_alert_could_not_be_sent(tmp_path: Path) -> None:
    pinged: list[str] = []
    script = tmp_path / "fail.sh"
    script.write_text("#!/bin/sh\ncat >/dev/null\nexit 3\n")
    script.chmod(0o755)
    env = {
        "DDRA_ALERT_COMMAND": str(script),
        "DDRA_ALERT_STATE": str(tmp_path / "sent.json"),
        "DDRA_ALERT_HEARTBEAT_URL": "https://deadman.example/ok",
    }
    out = StringIO()

    def ping(url: str) -> bool:
        pinged.append(url)
        return True

    code = cli.main(["check"], env=env, settings=Settings, out=out, now=lambda: 1000.0,
                    collect=lambda _s, _e: [Alert("down:never", "No heartbeat")], ping=ping)  # fmt: skip
    assert code == 1
    assert pinged == []
    assert "dead-man ping: skipped" in out.getvalue()


def test_the_linux_database_alert_names_a_linux_restart() -> None:
    alert = cli.database_alerts(Settings(_env_file=None, database_url="postgresql://u@127.0.0.1:1/x"))  # type: ignore[call-arg]
    assert len(alert) == 1
    assert "ddra-mac" not in alert[0].text
    assert "systemctl restart ddra-serve" in alert[0].text


def test_an_hours_setting_that_is_not_a_number_keeps_the_default_and_the_other_checks(tmp_path: Path) -> None:
    env = {"DDRA_BACKUP_DIR": str(tmp_path), "DDRA_BACKUP_MAX_AGE_H": "30h", "DDRA_BACKUP_COPY_MAX_AGE_H": "-1"}
    sizes = {"/full": (100, 95, 5)}
    found = host_checks.check({**env, "DDRA_ALERT_DISK_PATHS": "/full"}, usage=lambda p: sizes[p])
    assert [a.key for a in found] == ["backup:none", "disk:/full"]
    assert host_checks.setting_warnings(env) == [
        "DDRA_BACKUP_MAX_AGE_H is not a positive number of hours: using 30",
        "DDRA_BACKUP_COPY_MAX_AGE_H is not a positive number of hours: using 36",
    ]
    assert host_checks.hours({"X": "12"}, "X", 30.0) == 12.0


def test_one_check_that_fails_does_not_stop_the_others(tmp_path: Path) -> None:
    def broken(_path: str) -> tuple[int, int, int]:
        raise RuntimeError("boom")

    found = host_checks.check({"DDRA_BACKUP_DIR": str(tmp_path), "DDRA_ALERT_DISK_PATHS": "/x"}, usage=broken)
    assert [a.key for a in found] == ["backup:none", "check:disk:failed"]
