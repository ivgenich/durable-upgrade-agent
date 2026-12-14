"""`.github/ddra.toml` on the base branch: how the tests are installed and run (ecosystems.python.repo_config), the
preflight rules around it (bumps outside the test environment, the constraints hash rule, the config and the
test script unchanged), the agent's write policy, and the sdists the install may build (unchanged from base)."""

from pathlib import Path
from typing import Any

import pytest

from ddra.ecosystems import dispatch
from ddra.ecosystems.python import repo_config, sdists
from ddra.ecosystems.python.layout import Layout, Refusal
from ddra.ecosystems.python.sandbox import install_command
from ddra.sandbox.canonical_tree import CanonicalTree
from tests.unit.python.test_python_checks import no_github, pre  # noqa: F401 - the fixture is used by name

H1, H2, H3 = ("sha256:" + c * 64 for c in "abc")
CONFIG = """[install]
python = "3.12"
requirements = ["config/requirements-core.txt"]
constraints = ["constraints.txt"]

[test]
command = ["python", "-B", "scripts/ci-unittest.py", "--fast"]
"""
CORE = f"six==1.16.0 --hash={H1}\nattrs==25.1.0 --hash={H2}\n"
BASE = {
    ".github/ddra.toml": CONFIG,
    "pyproject.toml": '[project]\nname = "app"\nversion = "1"\nrequires-python = ">=3.12"\n',
    "config/requirements-core.txt": CORE,
    "constraints.txt": "six==1.16.0\nattrs==25.1.0\n",
    "scripts/ci-unittest.py": "import unittest\nunittest.main(module=None)\n",
    "evals/requirements.txt": f"rich==14.0.0 --hash={H3}\n",
    "app/__init__.py": "",
}


def reader(files: dict[str, str]) -> repo_config.Reader:
    return lambda rel: files[rel].encode() if rel in files else None


def test_the_config_decides_the_layout_and_the_test_command() -> None:
    found = dispatch.classify({k: v.encode() for k, v in BASE.items() if "/" not in k}, read=reader(BASE))
    assert found == Layout(
        "pip",
        "3.12",
        requirement_files=("config/requirements-core.txt",),
        hashed=True,
        constraint_files=("constraints.txt",),
        test_argv=("python", "-B", "scripts/ci-unittest.py", "--fast"),
        configured=True,
    )
    assert dispatch.test_cmd("pip", found) == "python -B scripts/ci-unittest.py --fast"
    assert found.install_inputs == ("config/requirements-core.txt", "constraints.txt")


def test_without_a_config_detection_is_unchanged() -> None:
    files = {"requirements.txt": f"six==1.16.0 --hash={H1}\n"}
    found = dispatch.classify({k: v.encode() for k, v in files.items()}, read=reader(files))
    assert found == Layout("pip", "3.12", requirement_files=("requirements.txt",), hashed=True)
    assert dispatch.test_cmd("pip", found) == "python -m pytest -q"


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"[test]": "[test]\nshell = true"}, "unknown keys"),
        ({'command = ["python"': 'command = ["bash"'}, "argv list starting with python"),
        ({'"config/requirements-core.txt"': '"../etc/requirements.txt"'}, "not allowed"),
        ({'"config/requirements-core.txt"': '"config/missing-requirements.txt"'}, "does not exist"),
        ({'"config/requirements-core.txt"': '"config/core.txt"'}, "not a requirements file name"),
        ({'python = "3.12"': 'python = "3.9"'}, "is not one of"),
        ({"[install]": "[install]\nuv_lock = true"}, "exactly one of"),
        ({"[install]": '[install]\nextras = ["x"]'}, "uv_lock only"),
        ({"[install]": "[nope]\n[install]"}, "unknown tables"),
    ],
)
def test_a_config_that_cannot_be_used_is_refused_with_its_reason(change: dict[str, str], why: str) -> None:
    text = CONFIG
    for old, new in change.items():
        text = text.replace(old, new, 1)
    files = {**BASE, ".github/ddra.toml": text}
    found = dispatch.classify({k: v.encode() for k, v in files.items() if "/" not in k}, read=reader(files))
    assert isinstance(found, Refusal)
    assert found.code == "repo_config_invalid"
    assert why in found.detail


def test_a_named_requirements_file_is_audited_whole() -> None:
    files = {**BASE, "config/requirements-core.txt": CORE + "-e ./evil\n"}
    found = dispatch.classify({k: v.encode() for k, v in files.items() if "/" not in k}, read=reader(files))
    assert isinstance(found, Refusal)
    assert found.code == "requirements_option_refused"


def test_an_include_is_read_relative_to_the_including_file() -> None:
    files = {**BASE, "config/requirements-core.txt": "-r requirements-more.txt\n" + CORE,
             "config/requirements-more.txt": "rich==14.0.0\n"}  # fmt: skip
    found = dispatch.classify({k: v.encode() for k, v in files.items() if "/" not in k}, read=reader(files))
    assert isinstance(found, Layout)
    assert found.hashed is False  # the included file's line has no hash
    files["config/requirements-more.txt"] = "-e ./x\n"
    found = dispatch.classify({k: v.encode() for k, v in files.items() if "/" not in k}, read=reader(files))
    assert isinstance(found, Refusal)
    assert found.code == "requirements_option_refused"


def test_an_include_outside_the_repository_is_refused_even_if_the_reader_would_serve_it() -> None:
    files = {**BASE, "config/requirements-core.txt": "-r ../../outside.txt\n" + CORE, "../outside.txt": "six==1\n"}
    found = dispatch.classify({k: v.encode() for k, v in files.items() if "/" not in k}, read=reader(files))
    assert isinstance(found, Refusal)
    assert "not a file of the repository" in found.detail


def test_constraints_need_pins_but_no_hashes_and_do_not_unset_hashed() -> None:
    files = {**BASE, "constraints.txt": "six>=1\n"}
    found = dispatch.classify({k: v.encode() for k, v in files.items() if "/" not in k}, read=reader(files))
    assert isinstance(found, Refusal)
    assert found.code == "requirements_unpinned"


# Preflight on checkouts.


def test_a_bump_in_an_install_input_is_read_with_hashes(tmp_path: Path, no_github: None) -> None:  # noqa: F811
    head = {**BASE, "config/requirements-core.txt": CORE.replace("six==1.16.0", "six==1.17.0"),
            "constraints.txt": "six==1.17.0\nattrs==25.1.0\n"}  # fmt: skip
    out: dict[str, Any] = pre(tmp_path, BASE, head)
    assert out["findings"] == []
    assert out["bumps"] == [["six", "1.16.0", "1.17.0"]]
    assert out["test_cmd"] == "python -B scripts/ci-unittest.py --fast"


def test_an_unhashed_bump_in_an_installed_file_is_missing_integrity(tmp_path: Path, no_github: None) -> None:  # noqa: F811
    head = {**BASE, "config/requirements-core.txt": CORE.replace(f"six==1.16.0 --hash={H1}", "six==1.17.0")}
    assert "missing_integrity" in pre(tmp_path, BASE, head)["findings"]


def test_a_constraints_only_bump_needs_no_hash(tmp_path: Path, no_github: None) -> None:  # noqa: F811
    out = pre(tmp_path, BASE, {**BASE, "constraints.txt": "six==1.17.0\nattrs==25.1.0\n"})
    assert out["findings"] == []
    assert out["bumps"] == [["six", "1.16.0", "1.17.0"]]


def test_a_bump_outside_the_install_inputs_names_the_file(tmp_path: Path, no_github: None) -> None:  # noqa: F811
    head = {**BASE, "evals/requirements.txt": f"rich==14.1.0 --hash={H3}\n"}
    out = pre(tmp_path, BASE, head)
    assert out["findings"] == ["bump_outside_test_env"]
    assert out["details"][0].startswith("evals/requirements.txt: evals/requirements.txt changed")


@pytest.mark.parametrize("path", [".github/ddra.toml", "scripts/ci-unittest.py"])
def test_the_config_and_the_test_script_must_be_unchanged(tmp_path: Path, no_github: None, path: str) -> None:  # noqa: F811
    out = pre(tmp_path, BASE, {**BASE, path: BASE[path] + "\n# changed\n"})
    assert out["findings"] == ["repo_config_changed"]


def test_a_config_added_by_the_pr_is_refused(tmp_path: Path, no_github: None) -> None:  # noqa: F811
    base = {k: v for k, v in BASE.items() if k != ".github/ddra.toml"}
    base["requirements.txt"] = CORE
    out = pre(tmp_path, base, {**base, ".github/ddra.toml": CONFIG})
    assert out["findings"] == ["repo_config_changed"]


def test_the_agent_may_not_write_the_config_or_the_test_script(tmp_path: Path) -> None:
    for rel, text in BASE.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    tree = CanonicalTree.from_dir(tmp_path)
    assert tree.test_cmd == "python -B scripts/ci-unittest.py --fast"
    for rel in ("scripts/ci-unittest.py", ".github/ddra.toml"):  # also refused by the base rules: this layer too
        assert "names it as part of how the tests run" in (tree.write_refusal(rel) or "")
    assert tree.write_refusal("app/core.py") is None


# Source builds: only sdists unchanged from base.

SDIST = "sha256:" + "d" * 64
LOCK = (
    'version = 1\n\n[[package]]\nname = "docopt"\nversion = "0.6.2"\n'
    'source = {{ registry = "https://pypi.org/simple" }}\n'
    'sdist = {{ url = "https://files.pythonhosted.org/packages/a2/55/docopt-{v}.tar.gz", hash = "{h}" }}\n'
)


def test_an_sdist_unchanged_from_base_may_be_built() -> None:
    lock = LOCK.format(v="0.6.2", h=SDIST).encode()
    pins = sdists.allowed(Layout("uv", "3.12"), {"uv.lock": lock}, {"uv.lock": lock})
    assert [(p.name, p.version, p.hashes) for p in pins] == [("docopt", "0.6.2", (SDIST,))]


@pytest.mark.parametrize(("version", "digest"), [("0.6.2", "sha256:" + "e" * 64), ("0.6.3", SDIST)])
def test_a_new_or_changed_sdist_is_not_built(version: str, digest: str) -> None:
    base = LOCK.format(v="0.6.2", h=SDIST).encode()
    head = LOCK.replace('version = "0.6.2"', f'version = "{version}"').format(v=version, h=digest).encode()
    assert sdists.allowed(Layout("uv", "3.12"), {"uv.lock": base}, {"uv.lock": head}) == []


def test_pip_pins_unchanged_from_base_are_candidates_and_includes_disable_builds() -> None:
    layout = Layout("pip", "3.12", requirement_files=("r.txt",), hashed=True)
    text = f"docopt==0.6.2 --hash={SDIST}\n".encode()
    assert [p.name for p in sdists.allowed(layout, {"r.txt": text}, {"r.txt": text})] == ["docopt"]
    with_include = b"-c pins.txt\n" + text
    assert sdists.allowed(layout, {"r.txt": with_include}, {"r.txt": with_include}) == []


def test_the_install_with_builds_fetches_first_and_uses_absolute_paths() -> None:
    layout = Layout("pip", "3.14", requirement_files=("config/requirements-core.txt",), hashed=True,
                    constraint_files=("constraints.txt",))  # fmt: skip
    pin = sdists.Pin("docopt", "0.6.2", (SDIST,))
    cmd = install_command(layout, "http://p:1", [pin])
    assert cmd.startswith("python3 -I -m venv /sandbox/venv && python3 -I -c ")
    assert "/sandbox/repo/config/requirements-core.txt && " in cmd
    assert f"-r {sdists.REQ_DIR}/0.txt -c /sandbox/repo/constraints.txt" in cmd
    plain = install_command(layout, "http://p:1")
    assert "-r /sandbox/repo/config/requirements-core.txt -c /sandbox/repo/constraints.txt" in plain
    assert "-I -c" not in plain


def test_the_build_runs_offline_from_the_fetched_files_only() -> None:
    script = sdists.build_script("/sandbox/venv", "/opt/ddra-build")
    assert "--no-index" in script
    assert "--no-build-isolation" in script
    assert "/opt/ddra-build/bin/python -I -m pip" in script
    assert "--offline --no-index --no-deps" in script


# The unittest forms of test weakening (a configured repo runs unittest through its own script).

UT = (
    "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n"
    "        self.assertEqual(1, 1)\n        self.assertTrue(True)\n"
)


@pytest.mark.parametrize(
    ("old", "new", "code"),
    [
        ("    def test_a", "    @unittest.skip('x')\n    def test_a", "test_skip_added"),
        ("    def test_a", "    @unittest.skipIf(True, 'x')\n    def test_a", "test_skip_added"),
        ("    def test_a", "    @unittest.skipUnless(False, 'x')\n    def test_a", "test_skip_added"),
        ("    def test_a", "    @unittest.expectedFailure\n    def test_a", "test_skip_added"),
        ("        self.assertEqual", "        self.skipTest('x')\n        self.assertEqual", "test_skip_added"),
        (
            "        self.assertEqual",
            "        raise unittest.SkipTest('x')\n        self.assertEqual",
            "test_skip_added",
        ),
        ("        self.assertTrue(True)\n", "", "assertions_reduced"),
    ],
)
def test_unittest_weakening_is_caught(old: str, new: str, code: str) -> None:
    from ddra.security import py_integrity

    found = py_integrity.check(
        {"ext/tests/test_x.py": UT.encode()}, {"ext/tests/test_x.py": UT.replace(old, new).encode()}
    )
    assert code in {f.code for f in found}


@pytest.mark.parametrize(
    "hook", ["def setUpModule():\n    pass\n", "def load_tests(loader, tests, pattern):\n    return None\n"]
)
def test_a_new_file_with_a_unittest_module_hook_is_caught(hook: str) -> None:
    from ddra.security import py_integrity

    found = py_integrity.check({}, {"ext/tests/test_new.py": hook.encode()})
    assert "test_hook_added" in {f.code for f in found}
