"""launchd agents rendered into a temp dir with launchctl injected: nothing is installed on the machine."""

import io
import os
import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from ddra.app import serve
from ddra.app.logs import BACKUPS, MAX_BYTES
from ddra.mac import cli, launchd, paths

UID = 501


def _layout(tmp_path: Path) -> launchd.Layout:
    return launchd.Layout(
        templates=paths.templates_dir(),
        agents_dir=tmp_path / "LaunchAgents",
        bin_dir=tmp_path / "venv" / "bin",
        state_dir=tmp_path / "Application Support" / "ddra",
        log_dir=tmp_path / "Logs" / "ddra",
    )


class Launchctl:
    def __init__(self, answers: dict[str, tuple[int, str]] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.answers = answers or {}

    def __call__(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(argv)
        return self.answers.get(argv[1], (0, ""))


def test_the_service_plist_keeps_the_service_alive_and_logs_to_a_rotating_file(tmp_path: Path) -> None:
    lay = _layout(tmp_path)
    plist = plistlib.loads(launchd.render(lay, "com.ddra.serve").encode())
    assert plist["Label"] == "com.ddra.serve"
    assert plist["KeepAlive"] is True
    assert plist["RunAtLoad"] is True
    log = str(lay.log_dir / "serve.log")
    assert plist["ProgramArguments"] == [str(lay.bin_dir / "ddra-serve"), "--log-file", log]
    assert plist["WorkingDirectory"] == str(lay.state_dir)
    assert "/usr/local/bin" in plist["EnvironmentVariables"]["PATH"]  # docker, for the on-demand start


def test_every_template_renders_to_a_valid_plist(tmp_path: Path) -> None:
    lay = _layout(tmp_path)
    rendered = {label: plistlib.loads(launchd.render(lay, label).encode()) for label in launchd.AGENTS}
    assert rendered["com.ddra.backup"]["ProgramArguments"][1:] == ["backup"]
    assert rendered["com.ddra.backup"]["StartCalendarInterval"] == {"Hour": 3, "Minute": 15}
    assert rendered["com.ddra.notify"]["ProgramArguments"][1:] == ["notify"]
    assert rendered["com.ddra.alert"]["ProgramArguments"][1:] == ["alert"]
    assert rendered["com.ddra.alert"]["StartInterval"] == 300


def test_install_writes_each_plist_and_bootstraps_it(tmp_path: Path) -> None:
    lay = _layout(tmp_path)
    ctl = Launchctl()
    launchd.install(lay, ctl, uid=UID)
    for label in launchd.AGENTS:
        path = lay.agents_dir / f"{label}.plist"
        assert plistlib.loads(path.read_bytes())["Label"] == label
        assert ["launchctl", "bootstrap", f"gui/{UID}", str(path)] in ctl.calls
    assert ctl.calls[0] == ["launchctl", "bootout", f"gui/{UID}/com.ddra.serve"]  # an older copy goes first
    assert lay.log_dir.is_dir()
    assert lay.state_dir.is_dir()


def test_install_stops_on_a_refused_bootstrap(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match=r"bootstrap com\.ddra\.serve failed"):
        launchd.install(_layout(tmp_path), Launchctl({"bootstrap": (5, "Input/output error")}), uid=UID)


def test_uninstall_boots_out_and_removes_the_files(tmp_path: Path) -> None:
    lay = _layout(tmp_path)
    launchd.install(lay, Launchctl(), uid=UID)
    ctl = Launchctl()
    lines = launchd.uninstall(lay, ctl, uid=UID)
    assert ["launchctl", "bootout", f"gui/{UID}/com.ddra.alert"] in ctl.calls
    assert not list(lay.agents_dir.glob("*.plist"))
    assert lines[0] == "com.ddra.serve: stopped, file removed"


def test_status_reads_launchctl_print() -> None:
    printed = "gui/501/com.ddra.serve = {\n\tstate = running\n\tpid = 4242\n\tlast exit code = 0\n}"
    ctl = Launchctl({"print": (0, printed)})
    states = launchd.status(ctl, uid=UID)
    assert states[0] == launchd.AgentState("com.ddra.serve", True, "running", 4242, "0")
    assert launchd.status(Launchctl({"print": (113, "Could not find service")}), uid=UID)[0].loaded is False


def test_install_dry_run_prints_and_changes_nothing(tmp_path: Path) -> None:
    lay = _layout(tmp_path)
    ctl = Launchctl()
    out = io.StringIO()
    assert cli.main(["install", "--dry-run"], out=out, launchctl=ctl, layout=lambda: lay) == 0
    assert ctl.calls == []
    assert not lay.agents_dir.exists()
    assert "<key>KeepAlive</key>" in out.getvalue()


def test_importing_ddra_mac_runs_nothing(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("DDRA_")} | {"HOME": str(tmp_path)}
    code = "import ddra.mac.cli as m; assert callable(m.main)"
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-2000:]
    assert list(tmp_path.iterdir()) == []  # no folder, log or plist was made


def test_ddra_serve_log_file_rotates(tmp_path: Path) -> None:
    seen: dict[str, Any] = {}
    serve.main(["--log-file", str(tmp_path / "logs" / "serve.log")], run=lambda *a, **k: seen.update(k))
    handler = seen["log_config"]["handlers"]["file"]
    assert handler["class"] == "logging.handlers.RotatingFileHandler"
    assert (handler["filename"], handler["maxBytes"], handler["backupCount"]) == (
        str(tmp_path / "logs" / "serve.log"),
        MAX_BYTES,
        BACKUPS,
    )
    seen.clear()
    serve.main([], run=lambda *a, **k: seen.update(k))
    assert "log_config" not in seen
