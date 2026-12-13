import json
from typing import Any

from ddra.security.lockfile_diff import check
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
