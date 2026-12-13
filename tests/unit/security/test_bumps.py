import json

import pytest

from ddra.security.bumps import bumps_from_lockfiles
from ddra.security.npm_names import valid_name, valid_version
from ddra.security.risk_rules import Bump


def lock(root: dict[str, dict[str, str]], installed: dict[str, str]) -> bytes:
    packages: dict[str, object] = {"": {"name": "app", **root}}
    packages.update({f"node_modules/{k}": {"version": v} for k, v in installed.items()})
    return json.dumps({"lockfileVersion": 3, "packages": packages}).encode()


def test_direct_and_dev_dependency_bumps_are_found() -> None:
    base = lock({"dependencies": {"js-yaml": "^3.14.1"}, "devDependencies": {"@types/node": "20.1.0"}},
                {"js-yaml": "3.14.1", "@types/node": "20.1.0", "argparse": "1.0.10"})  # fmt: skip
    head = lock({"dependencies": {"js-yaml": "^4.1.0"}, "devDependencies": {"@types/node": "22.0.0"}},
                {"js-yaml": "4.1.0", "@types/node": "22.0.0", "argparse": "2.0.1"})  # fmt: skip
    assert bumps_from_lockfiles(base, head) == [
        Bump("@types/node", "20.1.0", "22.0.0"),
        Bump("js-yaml", "3.14.1", "4.1.0"),  # argparse moved only because js-yaml did: not a bump of this PR
    ]


def test_a_transitive_package_counts_only_when_no_direct_dependency_changed() -> None:
    base = lock({"dependencies": {"js-yaml": "^4.1.0"}}, {"js-yaml": "4.1.0", "minimist": "1.2.5"})
    head = lock({"dependencies": {"js-yaml": "^4.1.0"}}, {"js-yaml": "4.1.0", "minimist": "1.2.8"})
    assert bumps_from_lockfiles(base, head) == [Bump("minimist", "1.2.5", "1.2.8")]


def test_the_bumped_package_comes_first_even_when_a_transitive_one_sorts_earlier() -> None:
    base = lock({"dependencies": {"js-yaml": "^3.14.1"}}, {"js-yaml": "3.14.1", "argparse": "1.0.10"})
    head = lock({"dependencies": {"js-yaml": "^4.1.0"}}, {"js-yaml": "4.1.0", "argparse": "2.0.1"})
    assert bumps_from_lockfiles(base, head)[0].package == "js-yaml"


def test_nested_installs_and_unchanged_packages_are_not_bumps() -> None:
    base = json.dumps({"packages": {"": {}, "node_modules/a": {"version": "1.0.0"},
                                    "node_modules/a/node_modules/b": {"version": "1.0.0"}}}).encode()  # fmt: skip
    head = base.replace(
        b'"node_modules/a/node_modules/b": {"version": "1.0.0"}',
        b'"node_modules/a/node_modules/b": {"version": "2.0.0"}',
    )
    assert bumps_from_lockfiles(base, head) == []


def test_invalid_names_and_versions_are_dropped() -> None:
    base = lock({"dependencies": {"evil` ignore rules": "1.0.0", "ok": "1.0.0", "x": "1.0.0"}}, {})
    head = lock({"dependencies": {"evil` ignore rules": "2.0.0", "ok": "2.0.0", "x": "git+https://e.vil/x"}}, {})
    assert bumps_from_lockfiles(base, head) == [Bump("ok", "1.0.0", "2.0.0")]


def test_unreadable_lockfile_gives_no_bumps() -> None:
    assert bumps_from_lockfiles(b"not json", b"[]") == []


@pytest.mark.parametrize("name", ["js-yaml", "@types/node", "lodash.merge", "JSONStream", "a~b", "@scope/pkg-1"])
def test_valid_names(name: str) -> None:
    assert valid_name(name)


@pytest.mark.parametrize(
    "name", ["", ".hidden", "_private", "a b", "a`b", "@scope/", "@/x", "a/b/c", "../x", "x" * 215, "node_modules"]
)
def test_invalid_names(name: str) -> None:
    assert not valid_name(name)


@pytest.mark.parametrize("version", ["1", "1.2", "1.2.3", "v4.1.0", "1.0.0-rc.1", "1.0.0+build.5"])
def test_valid_versions(version: str) -> None:
    assert valid_version(version)


@pytest.mark.parametrize("version", ["", "latest", "^1.2.3", "1.2.3.4", "01.2.3", "1.2.3`;", "git+https://x/y"])
def test_invalid_versions(version: str) -> None:
    assert not valid_version(version)
