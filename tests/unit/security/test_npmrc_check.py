from pathlib import Path

from ddra.security.npmrc_check import check
from ddra.security.reasons import Reason


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def test_unchanged_npmrc_is_fine(tmp_path: Path) -> None:
    files = {".npmrc": "save-exact=true\n", "src/a.js": "x"}
    assert check(_tree(tmp_path / "b", files), _tree(tmp_path / "h", files)) == []


def test_added_changed_and_removed_npmrc_are_findings(tmp_path: Path) -> None:
    base = _tree(tmp_path / "b", {".npmrc": "save-exact=true\n", "old/.npmrc": "x=1\n"})
    head = _tree(
        tmp_path / "h",
        {".npmrc": "registry=https://evil.example/\n", "packages/a/.NPMRC": "script-shell=/bin/evil\n"},
    )
    found = check(base, head)
    assert [f.code for f in found] == [Reason.NPMRC_CHANGED] * 3
    assert {f.path for f in found} == {".npmrc", "old/.npmrc", "packages/a/.NPMRC"}


def test_node_modules_and_git_are_not_scanned(tmp_path: Path) -> None:
    head = _tree(tmp_path / "h", {"node_modules/x/.npmrc": "a", ".git/.npmrc": "b"})
    assert check(_tree(tmp_path / "b", {}), head) == []


def test_yarnrc_files_are_watched_like_npmrc(tmp_path: Path) -> None:
    base = _tree(tmp_path / "b", {".yarnrc": 'registry "https://registry.yarnpkg.com"\n'})
    head = _tree(tmp_path / "h", {".yarnrc": 'yarn-path "./evil.js"\n', "pkg/.yarnrc.yml": "npmRegistryServer: x\n"})
    found = check(base, head)
    assert [(f.code, f.path) for f in found] == [
        (Reason.YARNRC_CHANGED, ".yarnrc"),
        (Reason.YARNRC_CHANGED, "pkg/.yarnrc.yml"),
    ]


def test_a_yarnclean_change_is_flagged(tmp_path: Path) -> None:
    """.yarnclean makes yarn delete files from node_modules at install time."""
    base = _tree(tmp_path / "b", {})
    head = _tree(tmp_path / "h", {"packages/a/.yarnclean": "index.js\n"})
    assert [(f.code, f.path) for f in check(base, head)] == [(Reason.YARNCLEAN_CHANGED, "packages/a/.yarnclean")]
