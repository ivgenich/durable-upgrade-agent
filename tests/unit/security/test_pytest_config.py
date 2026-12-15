"""The pytest twin of "scripts unchanged": pytest config, conftest.py files and the Python config files must be the
same in head and base (security.pytest_config), and the bumped packages come from the locks (security.python_bumps)."""

from pathlib import Path

import pytest

from ddra.security import python_bumps
from ddra.security.pytest_config import check
from ddra.security.reasons import Reason
from ddra.security.risk_rules import Bump

PYPROJECT = """[project]
name = "app"
requires-python = ">=3.11"
dependencies = ["httpx==0.27.0"]

[tool.pytest.ini_options]
addopts = "-q"
testpaths = ["tests"]

[tool.uv]
package = false
"""


def repos(tmp_path: Path, base: dict[str, str], head: dict[str, str]) -> tuple[Path, Path]:
    for side, files in (("base", base), ("head", head)):
        for rel, text in files.items():
            (tmp_path / side / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / side / rel).write_text(text)
    return tmp_path / "base", tmp_path / "head"


def codes(tmp_path: Path, base: dict[str, str], head: dict[str, str]) -> list[Reason]:
    return [f.code for f in check(*repos(tmp_path, base, head))]


BASE = {"pyproject.toml": PYPROJECT, "tests/conftest.py": "import pytest\n", "tests/test_a.py": "def test_a(): pass\n"}


def test_a_dependency_bump_alone_is_clean(tmp_path: Path) -> None:
    head = {**BASE, "pyproject.toml": PYPROJECT.replace("0.27.0", "0.28.1")}
    assert codes(tmp_path, BASE, head) == []


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"pyproject.toml": PYPROJECT.replace('"-q"', '"-q -p no:randomly --deselect tests/test_a.py"')},
         Reason.PYTEST_CONFIG_CHANGED),
        ({"pyproject.toml": PYPROJECT + "\n[tool.pytest]\nminversion = '9'\n"}, Reason.PYTEST_CONFIG_CHANGED),
        ({"pytest.ini": "[pytest]\naddopts = -k 'not slow'\n"}, Reason.PYTEST_CONFIG_CHANGED),
        ({"tox.ini": "[pytest]\naddopts = -x\n"}, Reason.PYTEST_CONFIG_CHANGED),
        ({"setup.cfg": "[tool:pytest]\naddopts = -x\n"}, Reason.PYTEST_CONFIG_CHANGED),
        ({"tests/conftest.py": "import pytest\ncollect_ignore = ['test_a.py']\n"}, Reason.PYTEST_CONFIG_CHANGED),
        ({"conftest.py": "def pytest_collection_modifyitems(items): items.clear()\n"}, Reason.PYTEST_CONFIG_CHANGED),
        ({"pyproject.toml": PYPROJECT.replace(">=3.11", ">=3.10")}, Reason.ENGINES_CHANGED),
        ({"pyproject.toml": PYPROJECT.replace("package = false", "package = true")}, Reason.PYTHON_CONFIG_CHANGED),
        ({".python-version": "3.10\n"}, Reason.PYTHON_CONFIG_CHANGED),
        ({"uv.toml": 'index-url = "https://pypi.evil.test/simple"\n'}, Reason.PYTHON_CONFIG_CHANGED),
        ({"pip.conf": "[global]\nindex-url = https://pypi.evil.test/simple\n"}, Reason.PYTHON_CONFIG_CHANGED),
    ],
)  # fmt: skip
def test_config_changes_go_to_a_human(tmp_path: Path, change: dict[str, str], code: Reason) -> None:
    assert codes(tmp_path, BASE, {**BASE, **change}) == [code]


def test_other_setup_cfg_sections_may_change(tmp_path: Path) -> None:
    base = {**BASE, "setup.cfg": "[metadata]\nversion = 1\n[tool:pytest]\naddopts = -q\n"}
    head = {**BASE, "setup.cfg": "[metadata]\nversion = 2\n[tool:pytest]\naddopts = -q\n"}
    assert codes(tmp_path, base, head) == []


def test_a_removed_conftest_is_a_change(tmp_path: Path) -> None:
    head = {k: v for k, v in BASE.items() if k != "tests/conftest.py"}
    assert codes(tmp_path, BASE, head) == [Reason.PYTEST_CONFIG_CHANGED]


UV_BASE = b"""version = 1
[[package]]
name = "app"
version = "0.1.0"
source = { virtual = "." }
dependencies = [{ name = "httpx" }]
[package.dev-dependencies]
dev = [{ name = "pytest" }]
[[package]]
name = "httpx"
version = "0.27.0"
source = { registry = "https://pypi.org/simple" }
[[package]]
name = "idna"
version = "3.7"
source = { registry = "https://pypi.org/simple" }
[[package]]
name = "pytest"
version = "8.4.2"
source = { registry = "https://pypi.org/simple" }
"""


def test_uv_bumps_prefer_direct_dependencies() -> None:
    head = UV_BASE.replace(b'"0.27.0"', b'"0.28.1"').replace(b'"3.7"', b'"3.10"').replace(b'"8.4.2"', b'"9.2.0"')
    assert python_bumps.from_uv_lock(UV_BASE, head) == [
        Bump("httpx", "0.27.0", "0.28.1"),
        Bump("pytest", "8.4.2", "9.2.0"),
    ]


def test_uv_transitive_bump_counts_when_nothing_direct_moved() -> None:
    assert python_bumps.from_uv_lock(UV_BASE, UV_BASE.replace(b'"3.7"', b'"3.10"')) == [Bump("idna", "3.7", "3.10")]


def test_requirement_pin_bumps_are_read_from_the_files() -> None:
    files = [(b"httpx==0.27.0\nidna==3.7\n", b"httpx==0.28.1\nidna==3.7\n"), (b"Py_Test==8.4.2\n", b"py-test==8.4.2\n")]
    assert python_bumps.from_requirements(files) == [Bump("httpx", "0.27.0", "0.28.1")]


def test_unreadable_locks_give_no_bumps() -> None:
    assert python_bumps.from_uv_lock(b"[[", UV_BASE) == []
