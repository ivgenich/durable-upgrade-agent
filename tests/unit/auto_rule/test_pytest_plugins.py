"""security/pytest_plugins.py: the plugin modules a head tree names, read without running anything."""

from pathlib import Path

import pytest

from ddra.security import pytest_plugins


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return tmp_path


@pytest.mark.parametrize(
    ("files", "cmd", "modules"),
    [
        ({}, "python -m pytest -q -p pkg.plug -p no:cacheprovider", {"pkg.plug"}),
        ({"tox.ini": "[pytest]\naddopts = -p a -pb\n"}, "python -m pytest", {"a", "b"}),
        ({"setup.cfg": "[tool:pytest]\naddopts = --strict-markers -p c\n"}, "python -m pytest", {"c"}),
        ({"pyproject.toml": '[tool.pytest]\naddopts = ["-p", "d"]\n'}, "python -m pytest", {"d"}),
        (
            {"pyproject.toml": '[project.entry-points.pytest11]\nx = "e.plugin:main"\n'},
            "python -m pytest",
            {"e.plugin"},
        ),
        ({"sub/conftest.py": "pytest_plugins: list[str] = ['f', 'g']\n"}, "python -m pytest", {"f", "g"}),
    ],
)
def test_each_place_a_plugin_is_named(files: dict[str, str], cmd: str, modules: set[str], tmp_path: Path) -> None:
    found = pytest_plugins.named(_tree(tmp_path, files), cmd)
    assert found.modules == frozenset(modules)
    assert not found.unresolved


@pytest.mark.parametrize(
    "files",
    [
        {"conftest.py": "pytest_plugins = [name for name in ('a',)]\n"},
        {"conftest.py": "pytest_plugins = PLUGINS\n"},
        {"conftest.py": "def broken(:\n"},
        {"pytest.ini": "[pytest]\naddopts = -p 'unclosed\n"},
        {"pyproject.toml": "not = [toml\n"},
    ],
)
def test_a_list_it_cannot_read_is_unresolved(files: dict[str, str], tmp_path: Path) -> None:
    assert pytest_plugins.named(_tree(tmp_path, files), "python -m pytest").unresolved


def test_a_path_is_touched_when_it_is_the_module_or_inside_it() -> None:
    paths = ["src/pkg/plug.py", "pkg/plug/__init__.py", "pkg/plug/hooks.py", "pkg/plugins.py", "src/calc.py"]
    assert pytest_plugins.touched(paths, {"pkg.plug"}) == [
        "pkg/plug/__init__.py",
        "pkg/plug/hooks.py",
        "src/pkg/plug.py",
    ]
