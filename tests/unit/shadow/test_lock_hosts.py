"""Lockfile hosts the sandbox proxy blocks, read from disk before the install."""

import json
from pathlib import Path

import pytest

from ddra.bench.real.build import OutOfScopeError
from ddra.sandbox.egress.proxy_program import ALLOWED_HOSTS
from ddra.shadow import failure, lock_hosts

REG = "https://registry.npmjs.org/ky/-/ky-2.0.0.tgz"
YARN_REG = "https://registry.yarnpkg.com/ky/-/ky-2.0.0.tgz#abc"


@pytest.mark.parametrize(
    ("resolved", "host"),
    [
        (REG, None),
        (YARN_REG, None),
        ("https://registry.npmjs.org:443/ky/-/ky-2.0.0.tgz", None),
        ("https://cdn.sheetjs.com/xlsx-0.20.3/xlsx-0.20.3.tgz", "cdn.sheetjs.com"),
        ("https://registry.npmjs.org:8443/ky/-/ky-2.0.0.tgz", None),  # npm: replace-registry-host
        ("http://registry.npmjs.org/ky/-/ky-2.0.0.tgz", None),  # npm: replace-registry-host
        ("http://registry.yarnpkg.com/ky/-/ky-2.0.0.tgz", "http://registry.yarnpkg.com"),
        ("https://registry.yarnpkg.com:8443/ky/-/ky-2.0.0.tgz", "registry.yarnpkg.com:8443"),
        ("https:cdn.example.com/x.tgz", "cdn.example.com"),
        ("https:/cdn.example.com/x.tgz", "cdn.example.com"),
        ("https:registry.npmjs.org/ky/-/ky-2.0.0.tgz", None),
        ("https:///x.tgz", "https:(no host)"),
        ("git+ssh://git@github.com/o/r.git#0123abc", "git+ssh://github.com"),
        ("git+https://github.com/o/r.git#0123abc", "git+https://github.com"),
        ("github:o/r#0123abc", "github:"),
        ("file:../local-pkg", None),
        ("link:../local-pkg", None),
        ("packages/workspace-a", None),
        ("../local-pkg", None),
    ],
)
def test_each_resolved_value(resolved: str, host: str | None) -> None:
    assert lock_hosts.blocked(resolved, "npm") == host


@pytest.mark.parametrize(
    ("resolved", "host"),
    [
        ("http://registry.npmjs.org/ky/-/ky-2.0.0.tgz", "http://registry.npmjs.org"),
        ("https://registry.npmjs.org:8443/ky/-/ky-2.0.0.tgz", "registry.npmjs.org:8443"),
        (REG, None),
        (YARN_REG, None),
    ],
)
def test_yarn_is_kept_strict(resolved: str, host: str | None) -> None:
    assert lock_hosts.blocked(resolved, "yarn") == host


def test_the_allow_list_is_the_proxy_one() -> None:
    assert all(lock_hosts.blocked(f"https://{h}/x.tgz", "yarn") is None for h in ALLOWED_HOSTS)


def _npm(tmp_path: Path, lock: dict[str, object], name: str = "package-lock.json") -> Path:
    (tmp_path / name).write_text(json.dumps(lock))
    return tmp_path


def test_npm_lockfile_v3_packages(tmp_path: Path) -> None:
    repo = _npm(tmp_path, {"lockfileVersion": 3, "packages": {
        "": {"name": "x"},
        "node_modules/ky": {"resolved": REG},
        "node_modules/xlsx": {"resolved": "https://cdn.sheetjs.com/xlsx-0.20.3/xlsx-0.20.3.tgz"},
        "packages/a": {"name": "a"},
        "node_modules/a": {"resolved": "packages/a", "link": True},
        "node_modules/b": {"version": "1.0.0"},  # no resolved: the configured registry
    }})  # fmt: skip
    assert lock_hosts.blocked_hosts(repo, "npm") == ["cdn.sheetjs.com"]
    with pytest.raises(lock_hosts.BlockedHostError) as caught:
        lock_hosts.check(repo, "npm")
    assert caught.value.hosts == ["cdn.sheetjs.com"]


def test_npm_lockfile_v1_nested_dependencies(tmp_path: Path) -> None:
    repo = _npm(tmp_path, {"lockfileVersion": 1, "dependencies": {
        "ky": {"resolved": REG, "dependencies": {"deep": {"resolved": "git+ssh://git@github.com/o/deep.git#1"}}},
    }})  # fmt: skip
    assert lock_hosts.blocked_hosts(repo, "npm") == ["git+ssh://github.com"]


def test_npm_shrinkwrap_is_read_in_place_of_package_lock(tmp_path: Path) -> None:
    repo = _npm(tmp_path, {"packages": {"node_modules/x": {"resolved": "https://example.com/x.tgz"}}},
                name="npm-shrinkwrap.json")  # fmt: skip
    assert lock_hosts.blocked_hosts(repo, "npm") == ["example.com"]
    _npm(tmp_path, {"packages": {"node_modules/y": {"resolved": "https://other.example/y.tgz"}}})
    assert lock_hosts.blocked_hosts(repo, "npm") == ["example.com"]  # package-lock.json is not read


def test_an_oversized_lockfile_ends_the_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _npm(tmp_path, {"packages": {"node_modules/ky": {"resolved": REG}}})
    monkeypatch.setattr(lock_hosts, "MAX_LOCK_BYTES", 10)
    with pytest.raises(OutOfScopeError, match="over 10"):
        lock_hosts.check(repo, "npm")


def test_a_lockfile_too_deep_to_parse_ends_the_case(tmp_path: Path) -> None:
    (tmp_path / "package-lock.json").write_text("[" * 200_000 + "]" * 200_000)
    with pytest.raises(OutOfScopeError, match="RecursionError") as caught:
        lock_hosts.check(tmp_path, "npm")
    assert not isinstance(caught.value, lock_hosts.BlockedHostError)
    assert not failure.stops_night(caught.value)


def test_registry_only_npm_lockfile_passes(tmp_path: Path) -> None:
    repo = _npm(tmp_path, {"packages": {"node_modules/ky": {"resolved": REG}}})
    lock_hosts.check(repo, "npm")  # no raise


def test_unreadable_or_missing_lockfile_is_left_to_the_install(tmp_path: Path) -> None:
    (tmp_path / "package-lock.json").write_text("{not json")
    assert lock_hosts.blocked_hosts(tmp_path, "npm") == []
    assert lock_hosts.blocked_hosts(tmp_path / "nowhere", "yarn") == []


YARN_V1 = """# THIS IS AN AUTOGENERATED FILE. DO NOT EDIT THIS FILE DIRECTLY.
# yarn lockfile v1


ky@^2.0.0:
  version "2.0.0"
  resolved "https://registry.yarnpkg.com/ky/-/ky-2.0.0.tgz#abc"
  integrity sha512-x

"xlsx@https://cdn.sheetjs.com/xlsx-0.20.3/xlsx-0.20.3.tgz":
  version "0.20.3"
  resolved "https://cdn.sheetjs.com/xlsx-0.20.3/xlsx-0.20.3.tgz#def"

left-pad@^1.0.0:
  version "1.3.0"
  resolved https://registry.npmjs.org/left-pad/-/left-pad-1.3.0.tgz

"local@file:../local":
  version "1.0.0"

"tool@github:o/tool":
  version "1.0.0"
  resolved "https://codeload.github.com/o/tool/tar.gz/0123abc"
"""


def test_yarn_v1_resolved_lines(tmp_path: Path) -> None:
    (tmp_path / "yarn.lock").write_text(YARN_V1)
    assert lock_hosts.blocked_hosts(tmp_path, "yarn") == ["cdn.sheetjs.com", "codeload.github.com"]


def test_yarn_reads_only_yarn_lock(tmp_path: Path) -> None:
    _npm(tmp_path, {"packages": {"node_modules/x": {"resolved": "https://example.com/x.tgz"}}})
    assert lock_hosts.blocked_hosts(tmp_path, "yarn") == []
