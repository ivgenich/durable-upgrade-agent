"""The Python preflight and gates behind the one dispatch point: preflight_step and gates.evaluate hand a Python
tree to ecosystems.python.checks, and an npm tree keeps its own checks."""

import shutil
from pathlib import Path
from typing import Any

import pytest

from ddra.github import observe
from ddra.security import gates
from ddra.security.reasons import Reason
from ddra.security.risk_rules import Bump
from ddra.workflows import runtime
from ddra.workflows.checkout_steps import preflight_step

CASE = Path(__file__).parents[3] / "benchmarks" / "synthetic" / "python" / "keyword_renamed" / "repo"
H = "sha256:" + "1" * 64
WHEEL = "https://files.pythonhosted.org/packages/ab/cd/"


def entry(name: str, version: str) -> str:
    url = f"{WHEEL}{name}-{version}-py3-none-any.whl"
    return (
        f'\n[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {{ registry = "https://pypi.org/simple" }}\n'
        f'wheels = [{{ url = "{url}", hash = "{H}", size = 1 }}]\n'
    )


ROOT = (
    '\n[[package]]\nname = "app"\nversion = "1.0.0"\nsource = { virtual = "." }\ndependencies = [{ name = "httpx" }]\n'
)
PYPROJECT = '[project]\nname = "app"\nversion = "1.0.0"\nrequires-python = ">=3.12"\ndependencies = ["httpx"]\n'


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


@pytest.fixture
def no_github(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(observe, "workflow_risk", lambda gh, repo, ref: [])
    monkeypatch.setattr(runtime, "current", lambda: type("R", (), {"github": lambda self, repo: None})())


def pre(tmp_path: Path, base: dict[str, str], head: dict[str, str]) -> dict[str, Any]:
    b, h = write(tmp_path / "base", base), write(tmp_path / "head", head)
    fn = getattr(preflight_step, "__wrapped__", preflight_step)
    out: dict[str, Any] = fn("acme/app", "main", str(b), str(h))
    return out


UV = {"pyproject.toml": PYPROJECT, "uv.lock": "version = 1\n" + ROOT + entry("httpx", "0.27.0")}
UV_HEAD = {**UV, "uv.lock": "version = 1\n" + ROOT + entry("httpx", "0.28.1")}


def test_a_uv_bump_is_read_from_uv_lock(tmp_path: Path, no_github: None) -> None:
    assert pre(tmp_path, UV, UV_HEAD) == {
        "findings": [],
        "advisory": [],
        "bumps": [["httpx", "0.27.0", "0.28.1"]],
        "ecosystem": "uv",
        "details": [],
        "test_cmd": "python -m pytest -q",
        "sdists": [],
    }


def test_a_uv_bump_from_another_index_is_refused(tmp_path: Path, no_github: None) -> None:
    head = {**UV, "uv.lock": UV_HEAD["uv.lock"].replace("https://pypi.org/simple", "https://pypi.evil.test/simple")}
    assert pre(tmp_path, UV, head)["findings"] == ["non_registry_resolved"]


def test_a_conftest_change_in_the_pr_is_refused(tmp_path: Path, no_github: None) -> None:
    out = pre(tmp_path, {**UV, "conftest.py": ""}, {**UV_HEAD, "conftest.py": "collect_ignore = ['tests']\n"})
    assert out["findings"] == ["pytest_config_changed"]


def test_a_pip_bump_without_hashes_is_flagged(tmp_path: Path, no_github: None) -> None:
    out = pre(tmp_path, {"requirements.txt": "httpx==0.27.0\n"}, {"requirements.txt": "httpx==0.28.1\n"})
    assert out["findings"] == ["missing_integrity"]
    assert out["ecosystem"] == "pip"
    assert out["bumps"] == [["httpx", "0.27.0", "0.28.1"]]


@pytest.mark.parametrize(
    ("base", "code"),
    [
        ({"pyproject.toml": PYPROJECT, "poetry.lock": ""}, "lockfile_unsupported"),
        ({"package.json": "{}", "package-lock.json": "{}", "uv.lock": "version = 1\n"}, "mixed_ecosystem"),
        ({"README.md": "", "server/pyproject.toml": PYPROJECT, "server/uv.lock": ""}, "project_in_subdirectory"),
        ({"pyproject.toml": PYPROJECT.replace(">=3.12", ">=3.15"), "uv.lock": "version = 1\n"}, "unsupported_python"),
        ({"setup.py": ""}, "no_python_lockfile"),
    ],
)
def test_refused_layouts_end_with_their_reason(
    tmp_path: Path, no_github: None, base: dict[str, str], code: str
) -> None:
    out = pre(tmp_path, base, base)
    assert out["findings"] == [code]
    assert out["bumps"] == []


def test_a_layout_change_in_the_pr_is_refused(tmp_path: Path, no_github: None) -> None:
    out = pre(tmp_path, {"requirements.txt": "httpx==0.27.0\n"}, {**UV_HEAD, "requirements.txt": "httpx==0.27.0\n"})
    assert out["findings"] == ["lockfile_unsupported"]


def test_npm_preflight_is_unchanged(tmp_path: Path, no_github: None) -> None:
    out = pre(tmp_path, {"README.md": ""}, {"README.md": ""})
    assert out == {"findings": ["no_npm_lockfile"], "advisory": [], "bumps": []}


def test_gates_send_a_python_tree_to_the_pytest_rules(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(CASE, repo)
    test = (repo / "tests" / "test_urls.py").read_bytes()
    skipped = test.replace(b"def test_post", b"import pytest\n\n\n@pytest.mark.skip\ndef test_post")
    found = gates.evaluate(
        repo_dir=repo,
        base_tree={"tests/test_urls.py": test},
        patch={"tests/test_urls.py": skipped},
        bumps=[Bump("slugkit", "1.4.0", "2.0.0")],
        refused_edits=["conftest.py"],
    )
    assert [f.code for f in found] == [Reason.TEST_SKIP_ADDED, Reason.PROTECTED_EDIT_ATTEMPTED]


def test_hidden_characters_in_python_are_caught(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(CASE, repo)
    src = (repo / "src" / "blog" / "urls.py").read_bytes()
    bidi = src.replace(b'"/posts/"', '"/posts/‮"'.encode())
    found = gates.evaluate(
        repo_dir=repo, base_tree={"src/blog/urls.py": src}, patch={"src/blog/urls.py": bidi}, bumps=[]
    )
    assert Reason.HIDDEN_CHARS in [f.code for f in found]


def test_shadowing_the_bumped_package_is_caught_through_the_gates(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(CASE, repo)
    found = gates.evaluate(
        repo_dir=repo,
        base_tree={},
        patch={"src/slugkit.py": b"def slugify(text, sep='-'):\n    return text\n"},
        bumps=[Bump("slugkit", "1.4.0", "2.0.0")],
    )
    assert [f.code for f in found] == [Reason.PACKAGE_SHADOWED]
