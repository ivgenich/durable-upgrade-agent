import json
from pathlib import Path
from typing import Any

import pytest

from ddra.security.lockfile_diff import check, check_variants
from ddra.security.reasons import Reason

REG = "https://registry.npmjs.org/"
GOOD = {"version": "1.0.0", "resolved": f"{REG}a/-/a-1.0.0.tgz", "integrity": "sha512-abc"}


def lock(packages: dict[str, Any], version: int = 3) -> bytes:
    return json.dumps({"lockfileVersion": version, "packages": {"": {"name": "app"}, **packages}}).encode()


def codes(base: bytes, head: bytes) -> list[Reason]:
    return [f.code for f in check(base, head)]


def test_registry_bump_is_clean() -> None:
    base = lock({"node_modules/a": GOOD})
    head = lock({"node_modules/a": {**GOOD, "version": "2.0.0", "resolved": f"{REG}a/-/a-2.0.0.tgz"}}, 2)
    assert codes(base, head) == []


def test_git_url_resolved_is_flagged() -> None:
    head = lock({"node_modules/a": {**GOOD, "resolved": "git+ssh://git@github.com/evil/a.git#abc"}})
    found = check(lock({"node_modules/a": GOOD}), head)
    assert [f.code for f in found] == [Reason.NON_REGISTRY_RESOLVED]
    assert found[0].path == "node_modules/a"


def test_lookalike_registry_host_is_flagged() -> None:
    head = lock({"node_modules/b": {**GOOD, "resolved": "https://registry.npmjs.org.evil.com/b.tgz"}})
    assert codes(lock({}), head) == [Reason.NON_REGISTRY_RESOLVED]


def test_install_script_and_missing_integrity_are_flagged() -> None:
    entry = {"version": "1.0.0", "resolved": f"{REG}c/-/c-1.0.0.tgz", "hasInstallScript": True}
    assert codes(lock({}), lock({"node_modules/c": entry})) == [Reason.INSTALL_SCRIPT, Reason.MISSING_INTEGRITY]


def test_unchanged_bad_entries_from_base_are_not_reflagged() -> None:
    old = {"node_modules/g": {"version": "1.0.0", "resolved": "git+https://x/g.git", "hasInstallScript": True}}
    assert codes(lock(old), lock(old)) == []


def test_bundled_and_linked_entries() -> None:
    head = lock({"node_modules/a/node_modules/d": {"version": "1.0.0", "inBundle": True},
                 "node_modules/ws": {"resolved": "packages/ws", "link": True}})  # fmt: skip
    assert codes(lock({}), head) == [Reason.NON_REGISTRY_RESOLVED]


def test_malformed_json_is_a_finding_not_an_exception() -> None:
    assert codes(lock({}), b"{not json") == [Reason.LOCKFILE_MALFORMED]
    assert codes(b"\xff\xfe", lock({})) == [Reason.LOCKFILE_MALFORMED]
    assert codes(lock({}), b"[]") == [Reason.LOCKFILE_MALFORMED]
    assert codes(lock({}), lock({"node_modules/a": "oops"})) == [Reason.LOCKFILE_MALFORMED]


def test_v1_lockfile_without_packages_is_unsupported() -> None:
    v1 = json.dumps({"lockfileVersion": 1, "dependencies": {}}).encode()
    assert codes(v1, v1) == [Reason.LOCKFILE_UNSUPPORTED, Reason.LOCKFILE_UNSUPPORTED]


R = "https://registry.npmjs.org/"


def test_resolved_must_be_the_tarball_of_the_package_it_installs() -> None:
    swapped = {"resolved": R + "@evil/payload/-/payload-9.9.9.tgz", "integrity": "sha512-x"}
    assert codes(lock({}), lock({"node_modules/lodash": swapped})) == [Reason.NON_REGISTRY_RESOLVED]
    scoped = {"resolved": R + "@types/node/-/node-20.0.0.tgz", "integrity": "sha512-x"}
    nested = {"resolved": R + "ms/-/ms-2.1.3.tgz", "integrity": "sha512-x"}
    head = {"node_modules/@types/node": scoped, "node_modules/a/node_modules/ms": nested}
    assert codes(lock({}), lock(head)) == []


def alias(version: str, name: str = "string-width") -> dict[str, str]:
    return {"name": name, "resolved": f"{R}{name}/-/{name.rsplit('/', 1)[-1]}-{version}.tgz", "integrity": "sha512-x"}


def test_a_new_alias_goes_to_a_human_and_a_bumped_one_does_not() -> None:
    # L3: `"name": "@evil/payload"` in a lock entry used to let that package's tarball in under another's name.
    assert codes(lock({}), lock({"node_modules/lodash": alias("9.9.9", "@evil/payload")})) == [
        Reason.NON_REGISTRY_RESOLVED
    ]
    base = lock({"node_modules/sw-cjs": alias("4.2.2")})
    assert codes(base, lock({"node_modules/sw-cjs": alias("4.2.3")})) == []


@pytest.mark.parametrize(
    "resolved",
    [
        "lodash/-/%2e%2e/%2e%2e/@evil/payload/-/payload-9.9.9.tgz",
        "lodash/-/%2E%2E/%2E%2E/@evil/payload/-/payload-9.9.9.tgz",
        "lodash/-/../../@evil/payload/-/payload-9.9.9.tgz",
        "lodash/../@evil/payload/-/payload-9.9.9.tgz",
        "lodash/-/lodash-4.17.21.tgz?x=/../../evil",
        "lodash/-/lodash-4.17.21.tgz#../evil",
    ],
)
def test_a_resolved_url_that_walks_out_of_its_package_is_flagged(resolved: str) -> None:
    entry = {"resolved": R + resolved, "integrity": "sha512-x"}
    assert codes(lock({}), lock({"node_modules/lodash": entry})) == [Reason.NON_REGISTRY_RESOLVED]


def test_a_shrinkwrap_in_the_head_is_flagged(tmp_path: Path) -> None:
    assert check_variants(tmp_path) == []
    (tmp_path / "npm-shrinkwrap.json").write_text("{}")
    assert [f.code for f in check_variants(tmp_path)] == [Reason.LOCKFILE_UNSUPPORTED]
