"""Every package.json range, root and workspace, must install from the registry through the lockfile (B2)."""

import json
from pathlib import Path

import pytest

from ddra.security.declared_deps import all_manifests, check, glob_match, special_range, workspace_manifests
from ddra.security.reasons import Reason
from ddra.security.scripts_check import MAX_WORKSPACE_MANIFESTS
from ddra.security.yarn_lock import parse

V1 = "# yarn lockfile v1\n\n"
INTEGRITY = "sha512-41Cifkg6e8TylSpdtTpeLVMqvSBEVzTttHvERD741+pnZ8ANv0004MRL43QKPDlK9cGvNp6NZWZUBlbGXYxxng=="
LOCK = (
    f'{V1}is-number@^7.0.0:\n  version "7.0.0"\n'
    f'  resolved "https://registry.yarnpkg.com/is-number/-/is-number-7.0.0.tgz"\n  integrity {INTEGRITY}\n'
)


def write(root: Path, rel: str, doc: dict[str, object]) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(json.dumps(doc))


@pytest.fixture
def mono(tmp_path: Path) -> Path:
    write(
        tmp_path,
        "package.json",
        {"private": True, "workspaces": ["packages/*"], "dependencies": {"is-number": "^7.0.0"}},
    )
    write(tmp_path, "packages/a/package.json", {"name": "a", "version": "1.2.0", "dependencies": {"b": "^1.0.0"}})
    write(tmp_path, "packages/b/package.json", {"name": "b", "version": "1.4.0"})
    write(tmp_path, "fixtures/x/package.json", {"dependencies": {"not-a-workspace": "^1"}})  # yarn never reads it
    return tmp_path


def codes(root: Path) -> list[Reason]:
    return [f.code for f in check(root, parse(LOCK.encode()))]


def test_a_locked_monorepo_with_a_linked_workspace_is_clean(mono: Path) -> None:
    assert [p.relative_to(mono).as_posix() for p in workspace_manifests(mono)[0]] == [
        "package.json", "packages/a/package.json", "packages/b/package.json"]  # fmt: skip
    assert codes(mono) == []


def test_a_workspace_range_missing_from_yarn_lock_goes_to_a_human(mono: Path) -> None:
    """The checker's `frozen_ws`: yarn --frozen-lockfile would resolve and install it live."""
    write(mono, "packages/a/package.json", {"name": "a", "version": "1.2.0", "dependencies": {"bar": "^1.0.0"}})
    found = check(mono, parse(LOCK.encode()))
    assert [(f.code, f.path) for f in found] == [(Reason.DEPENDENCY_NOT_LOCKED, "packages/a/package.json")]


def test_a_workspace_range_its_sibling_does_not_satisfy_goes_to_a_human(mono: Path) -> None:
    write(mono, "packages/a/package.json", {"name": "a", "version": "1.2.0", "devDependencies": {"b": "^2.0.0"}})
    assert codes(mono) == [Reason.DEPENDENCY_NOT_LOCKED]


@pytest.mark.parametrize(
    "spec",
    ["git+file:///sandbox/repo/vendor/bar.git", "link:/etc", "file:../x", "portal:../x", "github:u/r", "u/r",
     "https://example.com/x.tgz", "./vendor/x.tgz", "git://h/x.git"],
)  # fmt: skip
@pytest.mark.parametrize("field", ["dependencies", "devDependencies", "optionalDependencies", "peerDependencies"])
def test_non_registry_ranges_go_to_a_human_in_any_workspace(mono: Path, spec: str, field: str) -> None:
    write(mono, "packages/a/package.json", {"name": "a", "version": "1.2.0", field: {"bar": spec}})
    assert codes(mono) == [Reason.NON_REGISTRY_DEPENDENCY]


def test_resolutions_and_npm_trees_get_the_range_kind_rule(mono: Path) -> None:
    doc = json.loads((mono / "package.json").read_text())
    write(mono, "package.json", {**doc, "resolutions": {"**/x": "link:/etc"}})
    assert codes(mono) == [Reason.NON_REGISTRY_DEPENDENCY]
    assert [f.code for f in check(mono, None)] == [Reason.NON_REGISTRY_DEPENDENCY]  # npm: same rule, no lock rule


def test_registry_ranges_are_not_special() -> None:
    for spec in ["^1.0.0", "1.x", "latest", "npm:other@^1", ">=1 <2", "*"]:
        assert special_range(spec) is None


def test_odd_workspace_globs_fail_closed(tmp_path: Path) -> None:
    write(tmp_path, "package.json", {"workspaces": ["packages/{a,b}"]})
    assert [f.code for f in workspace_manifests(tmp_path)[1]] == [Reason.WORKSPACE_SCAN_INCOMPLETE]


@pytest.mark.parametrize(
    ("rel", "pattern", "expected"),
    [
        ("packages", "packages/**", True),  # `**` is zero or more folders (B3)
        ("packages/a", "packages/*/**", True),
        ("packages/a/b/c", "packages/**", True),
        ("packages/a", "packages/*", True),
        ("packages/a/b", "packages/*", False),
        ("packages/.evil", "packages/*", False),  # wildcards never match a dot folder (P1)
        ("packages/.evil/x", "packages/**", False),
        ("packages/.config", "packages/.config", True),  # unless the glob names it
        ("tools/x", "packages/**", False),
    ],
)
def test_glob_match_follows_node_glob(rel: str, pattern: str, expected: bool) -> None:
    assert glob_match(rel, pattern) is expected


@pytest.mark.parametrize(("glob", "where"), [("packages/**", "packages"), ("packages/*/**", "packages/a")])
def test_a_manifest_a_double_star_glob_reaches_is_read(tmp_path: Path, glob: str, where: str) -> None:
    """B3: `packages/**` was rewritten to `packages/*` and never matched `packages/package.json` itself."""
    write(tmp_path, "package.json", {"private": True, "workspaces": [glob]})
    write(tmp_path, f"{where}/package.json", {"name": "z", "version": "1.0.0", "dependencies": {"bar": "^1.0.0"}})
    assert [f.code for f in check(tmp_path, parse(LOCK.encode()))] == [Reason.DEPENDENCY_NOT_LOCKED]


def test_every_package_json_gets_the_range_kind_rule_workspace_or_not(tmp_path: Path) -> None:
    """Whatever the globs say, a git dependency in any manifest of the tree goes to a human."""
    write(tmp_path, "package.json", {"private": True, "workspaces": ["packages/*"]})
    write(tmp_path, "tools/odd/package.json", {"dependencies": {"bar": "git+file:///sandbox/repo/vendor/bar.git"}})
    write(tmp_path, "node_modules/x/package.json", {"dependencies": {"y": "link:/etc"}})  # installed, not the repo's
    found = check(tmp_path, parse(LOCK.encode()))
    assert [(f.code, f.path) for f in found] == [(Reason.NON_REGISTRY_DEPENDENCY, "tools/odd/package.json")]


@pytest.mark.parametrize("decoy", ["package.json", "packages/.evil/package.json"])
def test_only_packages_yarn_links_count_as_workspaces(mono: Path, decoy: str) -> None:
    """P1: yarn links neither the root nor a dot folder, so `bar@^1.0.0` would be fetched live."""
    doc = json.loads((mono / decoy).read_text()) if (mono / decoy).is_file() else {}
    write(mono, decoy, {**doc, "name": "bar", "version": "1.0.0"})
    write(mono, "packages/a/package.json", {"name": "a", "version": "1.2.0", "dependencies": {"bar": "^1.0.0"}})
    assert codes(mono) == [Reason.DEPENDENCY_NOT_LOCKED]


@pytest.mark.parametrize("glob", ["packages/a**", "../outside/*", "packages/{a,b}"])
def test_globs_this_module_cannot_match_like_yarn_fail_closed(tmp_path: Path, glob: str) -> None:
    write(tmp_path, "package.json", {"workspaces": [glob]})
    assert [f.code for f in workspace_manifests(tmp_path)[1]] == [Reason.WORKSPACE_SCAN_INCOMPLETE]


def test_a_non_workspace_range_the_base_already_has_is_not_the_prs_doing(tmp_path: Path) -> None:
    for tree in ("base", "head"):
        write(tmp_path / tree, "package.json", {"private": True, "workspaces": ["packages/*"]})
        write(tmp_path / tree, "examples/x/package.json", {"dependencies": {"app": "file:../.."}})
    write(tmp_path / "head", "examples/y/package.json", {"dependencies": {"app": "file:../.."}})
    found = check(tmp_path / "head", None, tmp_path / "base")
    assert [(f.code, f.path) for f in found] == [(Reason.NON_REGISTRY_DEPENDENCY, "examples/y/package.json")]
    write(tmp_path / "head", "package.json", {"private": True, "workspaces": ["packages/*", "examples/*"]})
    assert len(check(tmp_path / "head", None, tmp_path / "base")) == 2  # a workspace manifest gets no such pass


def test_more_manifests_than_the_cap_are_reported_not_dropped(tmp_path: Path) -> None:
    write(tmp_path, "package.json", {"name": "root"})
    for i in range(MAX_WORKSPACE_MANIFESTS + 1):
        write(tmp_path, f"examples/e{i:03}/package.json", {"name": f"e{i}"})
    found, findings = all_manifests(tmp_path)
    assert len(found) == MAX_WORKSPACE_MANIFESTS + 1
    assert [f.code for f in findings] == [Reason.WORKSPACE_SCAN_INCOMPLETE]
    assert [f.code for f in check(tmp_path, None)] == [Reason.WORKSPACE_SCAN_INCOMPLETE]
