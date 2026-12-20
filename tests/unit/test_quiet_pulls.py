"""Every `docker run` the sandbox makes passes --quiet: a pull's progress on stderr once became the tail of a failed
install and hid npm's own error (shadow basalt#38, 18 Dec 2026)."""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from ddra.sandbox import egress_proxy, install_record, python_sandbox, volumes
from ddra.sandbox.docker_runner import HELPER_IMAGE, Completed
from ddra.sandbox.egress_proxy import EgressNames


def _quiet_before_image(argv: list[str], image: str = HELPER_IMAGE) -> bool:
    return "run" in argv and "--quiet" in argv and argv.index("--quiet") < argv.index(image)


def test_volume_helpers_run_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake(args: list[str], **_kw: Any) -> Completed:
        calls.append(args)
        return Completed(0, "", 0.0, False)

    monkeypatch.setattr(volumes, "docker", fake)
    volumes.recreate_owned("ddra-v", run_id="r")
    volumes.fill_files("ddra-v", {"a.txt": b"x"}, run_id="r")
    runs = [c for c in calls if c[0] == "run"]
    assert len(runs) == 2
    assert all(_quiet_before_image(c) for c in runs)


class _StopError(Exception):
    pass


def _capture_popen(monkeypatch: pytest.MonkeyPatch, module: Any) -> list[list[str]]:
    seen: list[list[str]] = []

    def popen(args: list[str], **_kw: Any) -> subprocess.Popen[bytes]:
        seen.append(args)
        raise _StopError

    monkeypatch.setattr(module.subprocess, "Popen", popen)
    return seen


def test_exports_run_quiet(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen = _capture_popen(monkeypatch, volumes)
    with pytest.raises(_StopError):
        volumes.export_node_modules("ddra-deps", tmp_path / "a", run_id="r")
    with pytest.raises(_StopError):
        python_sandbox.export_site_packages("ddra-deps", tmp_path / "b", run_id="r")
    assert len(seen) == 2
    assert all(_quiet_before_image(argv) for argv in seen)


def test_install_record_helper_and_proxy_run_quiet() -> None:
    assert _quiet_before_image(install_record.helper_argv("ddra-deps", "r"))
    proxy = egress_proxy.proxy_argv(EgressNames("ddra-n", "ddra-p"), "r", lifetime_s=60, source="pass")
    assert _quiet_before_image(proxy, egress_proxy.PROXY_IMAGE)
