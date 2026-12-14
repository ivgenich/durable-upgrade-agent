"""What the Python install runs, without Docker: no build, no project install, PyPI only, hashes when the
requirements have them, no repository or user config, and a test container with no network."""

import pytest

from ddra.ecosystems.python import sandbox
from ddra.ecosystems.python.layout import Layout
from ddra.sandbox.checks import CheckResult

PROXY = "http://10.0.0.2:3128"


def test_uv_installs_the_lock_only_without_building_anything() -> None:
    cmd = sandbox.install_command(Layout("uv", "3.12", extras=("test",), groups=("dev",)), PROXY)
    assert cmd.startswith("uv sync --frozen --no-install-project --no-build --no-python-downloads ")
    assert "--default-index https://pypi.org/simple" in cmd
    assert "--extra test --group dev" in cmd


def test_pip_with_hashes_requires_them_and_installs_wheels_only() -> None:
    cmd = sandbox.install_command(Layout("pip", "3.12", requirement_files=("requirements.txt",), hashed=True), PROXY)
    assert " --isolated install " in cmd
    assert "--only-binary=:all: --require-hashes --no-deps -r requirements.txt" in cmd
    assert "--index-url https://pypi.org/simple" in cmd


def test_pip_without_hashes_still_installs_wheels_only() -> None:
    cmd = sandbox.install_command(Layout("pip", "3.12", requirement_files=("requirements.txt",)), PROXY)
    assert "--only-binary=:all: -r requirements.txt" in cmd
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
    marked = CheckResult(2, f"{tail}\n{sandbox.NEEDS_BUILD_MARK}: x", 1.0, False)
    assert sandbox.needs_build(marked)
    assert not sandbox.needs_build(CheckResult(1, tail, 1.0, False))
