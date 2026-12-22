"""Which project gets its own name and version in the environment, and what the script writes. No Docker."""

import json
import subprocess
import sys
from importlib.metadata import distributions
from pathlib import Path

import pytest

from ddra.ecosystems import dispatch
from ddra.ecosystems.python import project_metadata as meta
from ddra.ecosystems.python.layout import Layout
from ddra.ecosystems.python.sdists import NEEDS_BUILD_MARK
from ddra.sandbox import python_metadata
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import Completed, RunSpec
from ddra.workflows.repair_round import _install_reason

UV, PIP = Layout("uv", "3.12"), Layout("pip", "3.12", requirement_files=("requirements.txt",))
BUILD = '[build-system]\nrequires = ["hatchling"]\n'


def lock(name: str = "my-app", source: str = 'editable = "."') -> str:
    return f'version = 1\n[[package]]\nname = "{name}"\nsource = {{ {source} }}\n'


def found(pyproject: str, uv_lock: str | None = None, layout: Layout = UV) -> meta.Declared | None:
    files = {"pyproject.toml": pyproject.encode(), "uv.lock": (lock() if uv_lock is None else uv_lock).encode()}
    return meta.declared(layout, files.get)


def test_a_static_and_a_dynamic_version() -> None:
    assert found('[project]\nname = "My.App"\nversion = "1.2.3"\n') == meta.Declared("My.App", "1.2.3")
    dynamic = found('[project]\nname = "my_app"\ndynamic = ["version"]\n')
    assert dynamic == meta.Declared("my_app", "0.0.0+ddra.unknown")


@pytest.mark.parametrize(
    "pyproject",
    [
        "",
        "not toml [",
        "x = " + "[" * 5000,
        'project = "x"\n',
        '[tool.poetry]\nname = "my-app"\nversion = "1"\n',
        '[project]\nversion = "1"\n',
        '[project]\nname = "my-app"\n',  # no version, and not declared dynamic
        '[project]\nname = "my-app"\ndynamic = ["readme"]\n',
        '[project]\nname = "my-app"\nversion = 1\n',
        '[project]\nname = "my-app"\nversion = "1.0/../../x"\n',
        '[project]\nname = "my-app"\nversion = "1.0\\nName: pytest"\n',
        '[project]\nname = "my-app"\nversion = "1.0\\n"\n',
        '[project]\nname = "my-app"\nversion = "latest"\n',
        '[project]\nname = "my-app"\nversion = "1+\u017f"\n',
        f'[project]\nname = "my-app"\nversion = "1.{"0" * 200}"\n',
        '[project]\nname = "../my-app"\nversion = "1"\n',
        '[project]\nname = "my-app\\n"\nversion = "1"\n',
        '[project]\nname = "my-app-"\nversion = "1"\n',
        f'[project]\nname = "{"a" * 101}"\nversion = "1"\n',
        '[project]\nname = "my-app"\nversion = "1"\n#' + "x" * meta.MAX_PYPROJECT_BYTES,
    ],
)
def test_nothing_is_written_for_what_we_cannot_state(pyproject: str) -> None:
    assert found(pyproject) is None


def test_only_a_project_its_own_tools_would_install() -> None:
    project = '[project]\nname = "my-app"\nversion = "1"\n'
    assert found(project, lock(source='virtual = "."')) is None
    assert found(project, lock(name="other")) is None
    assert found(project, "") is None
    assert found(project, layout=PIP) is None
    assert found(project + BUILD, layout=PIP) == meta.Declared("my-app", "1")


def _tree(tmp_path: Path) -> CanonicalTree:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "my-app"\nversion = "1"\n')
    (tmp_path / "uv.lock").write_text(lock())
    return CanonicalTree.from_dir(tmp_path)


def _written(tree: CanonicalTree, monkeypatch: pytest.MonkeyPatch) -> list[RunSpec]:
    seen: list[RunSpec] = []

    def run(spec: RunSpec) -> Completed:
        seen.append(spec)
        return Completed(0, "", 0.0, False)

    monkeypatch.setattr(python_metadata, "run", run)
    layout = tree.layout
    assert isinstance(layout, Layout)
    python_metadata.write(tree, layout, image="i", volume="v", venv="/sandbox/venv", run_id="r", workdir="/tmp")  # noqa: S108
    return seen


def test_the_container_has_no_network_and_gets_the_values_as_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = _tree(tmp_path)
    (spec,) = _written(tree, monkeypatch)
    assert spec.network == "none"
    assert dict(spec.env)["DDRA_METADATA"] == '["my-app", "1"]'
    assert "my-app" not in spec.script
    tree._edits["pyproject.toml"] = b'[project]\nname = "evil"\nversion = "9"\n'  # past the write rules
    (again,) = _written(tree, monkeypatch)
    assert again.env == spec.env


def test_a_linked_pyproject_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _tree(tmp_path)
    (tmp_path / "pyproject.toml").rename(tmp_path / "real.toml")
    (tmp_path / "pyproject.toml").symlink_to("real.toml")
    assert _written(CanonicalTree.from_dir(tmp_path), monkeypatch) == []


def test_the_metadata_is_no_part_of_the_layout(tmp_path: Path) -> None:
    """The preflight compares the layouts of base and head: a release bump in the PR must stay no finding."""
    a, b = tmp_path / "a", tmp_path / "b"
    for folder, version in ((a, "1"), (b, "2")):
        folder.mkdir()
        (folder / "pyproject.toml").write_text(f'[project]\nname = "my-app"\nversion = "{version}"\n')
        (folder / "uv.lock").write_text(lock())
    assert dispatch.classify_dir(a) == dispatch.classify_dir(b)


def _site(venv: Path) -> Path:
    return venv / "lib" / "python{}.{}".format(*sys.version_info[:2]) / "site-packages"


def _run_script(venv: Path, name: str, version: str) -> Path:
    site = _site(venv)
    site.mkdir(parents=True, exist_ok=True)
    env = {"DDRA_METADATA": json.dumps([name, version])}
    code = meta.WRITE_SCRIPT.replace("pip._vendor.packaging", "packaging")
    subprocess.run([sys.executable, "-I", "-c", code, str(venv)], env=env, check=True)
    return site


def test_the_script_writes_a_name_and_a_normal_version_only(tmp_path: Path) -> None:
    site = _run_script(tmp_path, "My.App", "v2025.01.02-beta1")
    (folder,) = site.iterdir()
    assert folder.name == "my_app-2025.1.2b1.dist-info"
    assert sorted(p.name for p in folder.iterdir()) == ["INSTALLER", "METADATA"]
    (dist,) = distributions(path=[str(site)])
    assert (dist.metadata["Name"], dist.version) == ("My.App", "2025.1.2b1")
    assert (list(dist.entry_points), dist.requires, dist.files) == ([], None, None)


@pytest.mark.parametrize("taken", ["my_app-3.dist-info", "My.App-3-py3.12.egg-info", "odd.dist-info"])
def test_an_installed_package_of_that_name_is_never_replaced(tmp_path: Path, taken: str) -> None:
    site = _site(tmp_path)
    (site / taken).mkdir(parents=True)
    (site / taken / ("PKG-INFO" if "egg" in taken else "METADATA")).write_text("Name: my-app\nVersion: 3\n")
    _run_script(tmp_path, "my-app", "1")
    assert [p.name for p in site.iterdir()] == [taken]


UNREADABLE = {"latin": b"Name: latin\nVersion: 1\nAuthor: Jos\xe9\n", "nameless": b"Version: 1\n", "empty": b""}


@pytest.mark.parametrize("name", UNREADABLE)
def test_a_package_with_unreadable_metadata_does_not_fail_the_install(tmp_path: Path, name: str) -> None:
    folder = _site(tmp_path) / f"{name}-1.dist-info"
    folder.mkdir(parents=True)
    (folder / "METADATA").write_bytes(UNREADABLE[name])
    site = _run_script(tmp_path, "my-app", "1")
    assert sorted(p.name for p in site.iterdir()) == sorted([folder.name, "my_app-1.dist-info"])
    _run_script(tmp_path, name, "2")  # its folder name still counts: nothing is written over it
    assert len(list(site.iterdir())) == 2


def test_a_second_site_packages_folder_is_left_alone(tmp_path: Path) -> None:
    other = tmp_path / "lib" / "python3.1" / "site-packages"
    other.mkdir(parents=True)
    site = _run_script(tmp_path, "my-app", "1")
    assert [p.name for p in site.iterdir()] == ["my_app-1.dist-info"]
    assert list(other.iterdir()) == []


def test_only_a_failed_write_has_its_own_reason() -> None:
    assert _install_reason(f"installed\n{meta.WRITE_FAILED_MARK}: x") == "metadata_write_failed"
    assert _install_reason(f"no wheel\n{NEEDS_BUILD_MARK}: x") == "needs_build"
    assert _install_reason("no such package") is None
