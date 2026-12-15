"""What the Python install runs, without Docker: no build, no project install, PyPI only, hashes when the
requirements have them, no repository or user config, and a test container with no network."""

import contextlib
from collections.abc import Iterator
from pathlib import Path

import pytest

from ddra.ecosystems.python.layout import Layout
from ddra.ecosystems.python.sdists import NEEDS_BUILD_MARK
from ddra.sandbox import egress_proxy, python_images, volumes
from ddra.sandbox import python_sandbox as sandbox
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.sandbox.docker_runner import Completed, RunSpec

PROXY = "http://10.0.0.2:3128"


def test_uv_installs_the_lock_only_without_building_anything() -> None:
    cmd = sandbox.install_command(Layout("uv", "3.12", extras=("test",), groups=("dev",)), PROXY)
    assert cmd.startswith("uv sync --project /sandbox/repo --frozen --no-install-project --no-install-workspace ")
    assert " --no-install-workspace --no-build --no-python-downloads " in cmd
    assert "--no-sources" not in cmd  # uv 0.13.13: "'--frozen' cannot be used with '--no-sources'"
    assert "--default-index https://pypi.org/simple" in cmd
    assert "--extra test --group dev" in cmd


def test_pip_with_hashes_requires_them_and_installs_wheels_only() -> None:
    cmd = sandbox.install_command(Layout("pip", "3.12", requirement_files=("requirements.txt",), hashed=True), PROXY)
    assert " --isolated install " in cmd
    assert "--only-binary=:all: --require-hashes --no-deps -r /sandbox/repo/requirements.txt" in cmd
    assert "--index-url https://pypi.org/simple" in cmd


def test_pip_without_hashes_still_installs_wheels_only() -> None:
    cmd = sandbox.install_command(Layout("pip", "3.12", requirement_files=("requirements.txt",)), PROXY)
    assert "--only-binary=:all: -r /sandbox/repo/requirements.txt" in cmd
    assert "--require-hashes" not in cmd


def test_an_odd_requirements_file_name_is_refused() -> None:
    with pytest.raises(ValueError, match="unexpected requirements file name"):
        sandbox.install_command(Layout("pip", "3.12", requirement_files=("a b.txt;id",)), PROXY)


def test_no_config_file_applies_and_python_is_never_downloaded() -> None:
    env = dict(sandbox.INSTALL_ENV)
    assert env["UV_NO_CONFIG"] == "1"
    assert env["UV_PYTHON_DOWNLOADS"] == "never"
    assert env["PIP_CONFIG_FILE"] == "/dev/null"
    assert {"uv.toml", "pip.conf", ".python-version"} <= sandbox.INSTALL_SKIP


@pytest.mark.parametrize(
    "tail",
    [
        "error: Distribution `pyspark==3.5.8 @ registry+https://pypi.org/simple` can't be installed because it is "
        "marked as `--no-build` but has no binary distribution",
        "ERROR: Could not find a version that satisfies the requirement docopt==0.6.2 (from versions: none)",
    ],
)
def test_a_missing_wheel_is_recognised(tail: str) -> None:
    assert sandbox._NEEDS_BUILD.search(tail)
    marked = CheckResult(2, f"{tail}\n{NEEDS_BUILD_MARK}: x", 1.0, False)
    assert sandbox.needs_build(marked)
    assert not sandbox.needs_build(CheckResult(1, tail, 1.0, False))


def test_the_install_container_starts_outside_the_repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The RunSpec itself, not only the constant: a working directory in the repo puts repo modules on sys.path."""
    seen: list[RunSpec] = []

    @contextlib.contextmanager
    def session(*a: object, **k: object) -> Iterator[object]:
        yield type("E", (), {"proxy_url": "http://p:1", "network": "n", "env": (), "records": lambda self: ()})()

    def run(spec: RunSpec) -> Completed:
        seen.append(spec)
        return Completed(1, "", 0.0, False)

    monkeypatch.setattr(python_images, "ensure", lambda minor: "img")
    monkeypatch.setattr(volumes, "fill", lambda *a, **k: None)
    monkeypatch.setattr(egress_proxy, "session", session)
    monkeypatch.setattr(sandbox, "run", run)
    (tmp_path / "requirements.txt").write_text("six==1.16.0\n")
    sandbox.install(CanonicalTree.from_dir(tmp_path), run_id="r", snapshot_dir=tmp_path / "s")
    assert [s.workdir for s in seen] == ["/tmp"]  # noqa: S108 - the container's private tmpfs


def test_the_install_runs_outside_the_repo_in_isolated_mode() -> None:
    """Pinned so a refactor cannot quietly bring back cwd = repo or a non-isolated interpreter."""
    pip = sandbox.install_command(Layout("pip", "3.12", requirement_files=("requirements.txt",)), "http://p:1")
    assert pip.startswith("python3 -I -m venv ")
    assert "/venv/bin/python -I -m pip " in pip
    assert "-r /sandbox/repo/requirements.txt" in pip
    uv = sandbox.install_command(Layout("uv", "3.12"), "http://p:1")
    assert "--project /sandbox/repo" in uv
    assert "--no-install-workspace" in uv
    assert sandbox.INSTALL_WORKDIR == "/tmp"  # noqa: S108 - the container's private tmpfs
