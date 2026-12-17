"""The helper containers (volumes, install record, node_modules and site-packages export) run under the configured
sandbox runtime: gVisor when DDRA_SANDBOX_RUNTIME=runsc, so no helper that touches install output stays on runc."""

import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from ddra.sandbox import docker_host, install_record, python_sandbox, volumes
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import HELPER_IMAGE, Completed


class StopError(Exception):
    """Raised by the fake Popen: the export's argv is all these tests need."""


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[list[str]]]:
    seen: list[list[str]] = []

    def fake_docker(args: list[str], **_: object) -> Completed:
        seen.append(["docker", *args])
        return Completed(0, "", 0.0, False)

    def fake_popen(args: list[str], **_: object) -> None:
        seen.append(list(args))
        raise StopError

    monkeypatch.setattr(volumes, "docker", fake_docker)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    yield seen
    docker_host.configure()


def _helper_runs(calls: list[list[str]]) -> list[list[str]]:
    return [c for c in calls if c[1] == "run" and HELPER_IMAGE in c]


def _exercise(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text("{}")
    tree = CanonicalTree.from_dir(tmp_path)
    volumes.recreate_owned("ddra-v1", run_id="r")
    volumes.fill("ddra-v2", tree, run_id="r")
    volumes.fill_files("ddra-v3", {"a.js": b"1"}, run_id="r")
    with pytest.raises(StopError):
        volumes.export_node_modules("ddra-v2", tmp_path / "out", run_id="r")
    with pytest.raises(StopError):
        python_sandbox.export_site_packages("ddra-v2", tmp_path / "sp", run_id="r")


def test_under_runsc_every_helper_gets_the_runtime_flag(tmp_path: Path, calls: list[list[str]]) -> None:
    docker_host.configure(runtime="runsc")
    _exercise(tmp_path)
    helpers = _helper_runs(calls)
    assert len(helpers) == 5
    assert all("--runtime=runsc" in c for c in helpers), helpers
    assert "--runtime=runsc" in install_record._helper_argv("ddra-v2", "r")


def test_under_runc_no_runtime_flag_is_added(tmp_path: Path, calls: list[list[str]]) -> None:
    docker_host.configure(runtime="runc")
    _exercise(tmp_path)
    helpers = _helper_runs(calls)
    assert len(helpers) == 5
    assert not any(a.startswith("--runtime") for c in helpers for a in c)
    assert not any(a.startswith("--runtime") for a in install_record._helper_argv("ddra-v2", "r"))
