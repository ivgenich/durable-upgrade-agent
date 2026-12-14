"""The post-install check: what the installer recorded must be what the lockfile says (defence behind the preflight)."""

import json

from ddra.sandbox import install_record
from ddra.sandbox.install_record import verify_npm, verify_yarn

INTEGRITY = "sha512-41Cifkg6e8TylSpdtTpeLVMqvSBEVzTttHvERD741+pnZ8ANv0004MRL43QKPDlK9cGvNp6NZWZUBlbGXYxxng=="
URL = "https://registry.yarnpkg.com/is-number/-/is-number-7.0.0.tgz#7535345b896734d5f80c4d06c50955527a14f12b"
LOCK = (
    f'# yarn lockfile v1\n\nis-number@^7.0.0:\n  version "7.0.0"\n  resolved "{URL}"\n  integrity {INTEGRITY}\n'
).encode()


def integrity(entries: dict[str, str]) -> bytes:
    return json.dumps({"lockfileEntries": entries, "flags": []}).encode()


def test_yarn_record_matching_the_lock_passes() -> None:
    assert verify_yarn(LOCK, integrity({"is-number@^7.0.0": URL})) is None


def test_yarn_installed_a_pattern_the_lock_does_not_have() -> None:
    """The workspace-range gap: yarn resolved `bar@^1.0.0` live, outside yarn.lock."""
    problem = verify_yarn(LOCK, integrity({"is-number@^7.0.0": URL, "bar@^1.0.0": "https://registry.yarnpkg.com/b"}))
    assert problem is not None
    assert "bar@^1.0.0" in problem


def test_yarn_installed_from_another_url() -> None:
    assert verify_yarn(LOCK, integrity({"is-number@^7.0.0": "https://registry.yarnpkg.com/evil.tgz"})) is not None


def test_yarn_without_a_record_fails_unless_nothing_is_locked() -> None:
    assert verify_yarn(LOCK, None) is not None
    assert verify_yarn(b"# yarn lockfile v1\n\n", None) is None


def npm_lock(packages: dict[str, object]) -> bytes:
    return json.dumps({"lockfileVersion": 3, "packages": {"": {"name": "w"}, **packages}}).encode()


def test_npm_record_must_be_a_subset_of_package_lock() -> None:
    pkg = {"version": "7.0.0", "resolved": URL, "integrity": INTEGRITY}
    lock = npm_lock({"node_modules/is-number": pkg})
    assert verify_npm(lock, json.dumps({"packages": {"node_modules/is-number": pkg}}).encode()) is None
    extra = {"node_modules/is-number": pkg, "node_modules/bar": {"version": "1.0.0"}}
    assert verify_npm(lock, json.dumps({"packages": extra}).encode()) is not None
    swapped = {"node_modules/is-number": {**pkg, "resolved": "https://registry.npmjs.org/evil.tgz"}}
    assert verify_npm(lock, json.dumps({"packages": swapped}).encode()) is not None


def test_the_link_check_refuses_links_out_of_the_volume() -> None:
    assert "readlink -m" in install_record.LINK_CHECK
    assert "/sandbox/*) ;;" in install_record.LINK_CHECK
    assert f"exit {install_record.EXIT_LINK}" in install_record.LINK_CHECK


def test_yarn_may_record_a_pattern_against_another_locked_url() -> None:
    """decap-cms 5178: a workspace install records react-redux@^4.0.0 with the 7.2.3 tarball; both are locked."""
    other = "https://registry.yarnpkg.com/is-number/-/is-number-6.0.0.tgz"
    lock = LOCK + f'\nis-number@^6.0.0:\n  version "6.0.0"\n  resolved "{other}"\n  integrity {INTEGRITY}\n'.encode()
    assert verify_yarn(lock, integrity({"is-number@^7.0.0": other, "is-number@^6.0.0": URL})) is None


def test_yarn_may_resolve_an_unlocked_range_to_a_locked_tarball() -> None:
    """decap-cms 6305: a dependency asks for debug@^4.3.3, which yarn.lock lacks; yarn uses a locked debug."""
    assert verify_yarn(LOCK, integrity({"is-number@^7.0.0": URL, "is-number@^7.0.1": URL})) is None
