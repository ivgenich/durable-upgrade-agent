"""The post-install check: what the installer recorded must be what the lockfile says (defence behind the preflight)."""

import json

import pytest

from ddra.sandbox import install_record
from ddra.sandbox.bounded_capture import Captured
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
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


def test_npm_installed_with_another_integrity_than_package_lock() -> None:
    pkg = {"version": "7.0.0", "resolved": URL, "integrity": INTEGRITY}
    other = {**pkg, "integrity": "sha512-" + "A" * 86 + "=="}
    problem = verify_npm(
        npm_lock({"node_modules/is-number": pkg}), json.dumps({"packages": {"node_modules/is-number": other}}).encode()
    )
    assert problem is not None
    assert "integrity" in problem


def test_yarn_record_with_an_empty_map_is_refused_while_the_lock_has_entries() -> None:
    """P2: code that ran during the install rewrote .yarn-integrity to `{"lockfileEntries": {}}`."""
    assert verify_yarn(LOCK, integrity({})) is not None
    assert verify_yarn(b"# yarn lockfile v1\n\n", integrity({})) is None


def tree_with(files: dict[str, bytes]) -> CanonicalTree:
    return CanonicalTree({p: BaseFile(c, sha256(c), False) for p, c in files.items()}, {})


def pkg(name: str, version: str, **extra: object) -> bytes:
    return json.dumps({"name": name, "version": version, **extra}).encode()


YARN_TREE = tree_with({"yarn.lock": LOCK, "test/fixtures/node_modules/odd/package.json": pkg("odd", "9.9.9")})


@pytest.mark.parametrize(
    "installed",
    [
        {"node_modules/is-number/package.json": pkg("is-number", "7.0.0")},
        {"packages/a/node_modules/is-number/package.json": pkg("is-number", "7.0.0")},  # a workspace's own
        {"node_modules/is-number/test/node_modules/fake/package.json": pkg("fake", "0.0.1")},  # a tarball's fixture
        {"test/fixtures/node_modules/odd/package.json": pkg("odd", "9.9.9")},  # the repo's own file
        {"node_modules/.cache/x/package.json": pkg("x", "1.0.0")},  # not a package folder
    ],
)
def test_yarn_installed_packages_the_lock_pins_pass(installed: dict[str, bytes]) -> None:
    assert install_record.verify_installed("yarn", YARN_TREE, installed) is None


@pytest.mark.parametrize(
    "installed",
    [
        {"node_modules/bar/package.json": pkg("bar", "1.0.0")},  # B2/B3: a package yarn.lock lacks
        {"node_modules/is-number/package.json": pkg("is-number", "7.0.1")},  # another version
        {"node_modules/is-number/node_modules/bar/package.json": pkg("bar", "1.0.0")},  # nested, not bundled
        {  # P4: declared bundled but not shipped, so yarn fetched bar 2.0.0 live
            "node_modules/is-number/package.json": pkg("is-number", "7.0.0", bundledDependencies=["bar"]),
            "node_modules/is-number/node_modules/bar/package.json": pkg("bar", "2.0.0"),
        },
        {  # the same with `bundleDependencies: true`
            "node_modules/is-number/package.json": pkg("is-number", "7.0.0", bundleDependencies=True),
            "node_modules/is-number/node_modules/bar/package.json": pkg("bar", "2.0.0"),
        },
        {"packages/a/node_modules/@evil/is-number/package.json": pkg("is-number", "7.0.0")},  # name is the folder
        {"node_modules/is-number/package.json": b"{not json"},
    ],
)
def test_yarn_installed_packages_the_lock_does_not_pin_are_refused(installed: dict[str, bytes]) -> None:
    """P2: what is on disk must be what yarn.lock pins, whatever .yarn-integrity says."""
    assert install_record.verify_installed("yarn", YARN_TREE, installed) is not None


def test_yarn_aliases_and_scopes_are_named_by_their_folder() -> None:
    lock = LOCK + f'\n"@s/n@^1.0.0", "cjs@npm:is-number@^7.0.0":\n  version "1.0.0"\n  resolved "{URL}"\n'.encode()
    tree = tree_with({"yarn.lock": lock})
    ok = {"node_modules/@s/n/package.json": pkg("@s/n", "1.0.0"), "node_modules/cjs/package.json": pkg("x", "1.0.0")}
    assert install_record.verify_installed("yarn", tree, ok) is None
    assert install_record.verify_installed("yarn", tree, {"node_modules/@s/m/package.json": pkg("@s/n", "1.0.0")})


def test_npm_installed_packages_must_match_package_lock_by_path() -> None:
    tree = tree_with({"package-lock.json": npm_lock({"node_modules/is-number": {"version": "7.0.0"}})})
    assert (
        install_record.verify_installed("npm", tree, {"node_modules/is-number/package.json": pkg("i", "7.0.0")}) is None
    )
    assert install_record.verify_installed("npm", tree, {"node_modules/is-number/package.json": pkg("i", "7.0.1")})
    assert install_record.verify_installed("npm", tree, {"node_modules/bar/package.json": pkg("bar", "7.0.0")})
    v1 = tree_with({"package-lock.json": json.dumps({"lockfileVersion": 1, "dependencies": {}}).encode()})
    assert install_record.verify_installed("npm", v1, {"node_modules/bar/package.json": pkg("bar", "7.0.0")}) is None


def test_npm_bundled_packages_are_checked_against_their_inbundle_entries() -> None:
    lock = npm_lock({"node_modules/p": {"version": "1.0.0"},
                     "node_modules/p/node_modules/b": {"version": "2.0.0", "inBundle": True}})  # fmt: skip
    tree = tree_with({"package-lock.json": lock})
    parent = pkg("p", "1.0.0", bundleDependencies=["b"])
    shipped = {"node_modules/p/package.json": parent, "node_modules/p/node_modules/b/package.json": pkg("b", "2.0.0")}
    assert install_record.verify_installed("npm", tree, shipped) is None
    other = {**shipped, "node_modules/p/node_modules/b/package.json": pkg("b", "2.0.1")}
    assert install_record.verify_installed("npm", tree, other) is not None


def test_reading_manifests_is_bounded_and_fails_past_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    # R2-01 (install_record): the host never holds more than about MAX_MANIFESTS_BYTES of manifests.
    seen: dict[str, object] = {}

    def fake_capture(argv: list[str], **kw: object) -> Captured:
        seen.update(kw, argv=argv)
        return Captured(-9, b"", b"", install_record.MAX_MANIFESTS_BYTES + 1, 1.0, False, True)

    monkeypatch.setattr(install_record, "capture", fake_capture)
    with pytest.raises(RuntimeError, match="over"):
        install_record.read_installed("ddra-vol", run_id="r1")
    assert seen["max_bytes"] == install_record.MAX_MANIFESTS_BYTES
    argv = seen["argv"]
    assert isinstance(argv, list)
    assert argv[argv.index("--log-driver") + 1] == "none"
    assert argv[argv.index("--name") + 1].startswith("ddra-r1-manifests-")
