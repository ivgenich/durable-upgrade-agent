"""yarn v1 bundled dependencies: a package yarn.lock does not pin passes only when it is in a pinned parent's own
tarball (proved by the yarn.lock integrity), and nothing else unpinned passes."""

import base64
import hashlib
import io
import json
import tarfile
from pathlib import Path
from typing import Any

import pytest

from ddra.sandbox import checks, install_record, yarn_cache
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.yarn_bundled import Bundled, enclosing, matches, package_jsons
from ddra.security.yarn_lock import parse
from tests.unit.test_installers import _fake_install


def pkg(name: str, version: str, **extra: object) -> bytes:
    return json.dumps({"name": name, "version": version, **extra}).encode()


def tgz(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel, data in files.items():
            info = tarfile.TarInfo(rel)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def sri(data: bytes, algo: str = "sha512") -> str:
    return f"{algo}-" + base64.b64encode(hashlib.new(algo, data).digest()).decode()


PARENT = pkg("p", "1.0.0", bundleDependencies=["b"], dependencies={"b": "^2.0.0"})
B = pkg("b", "2.0.0", dependencies={"t": "^1.0.0"})
T = pkg("t", "1.0.0")  # b's own dependency: packed by npm, not named in the list
TARBALL = tgz({
    "package/package.json": PARENT,
    "package/node_modules/b/package.json": B,
    "package/node_modules/b/node_modules/t/package.json": T,
    "package/node_modules/b/fixtures/node_modules/x/package.json": pkg("x", "0.0.1"),
})  # fmt: skip
INSTALLED = {
    "node_modules/p/package.json": PARENT,
    "node_modules/p/node_modules/b/package.json": B,
    "node_modules/p/node_modules/b/node_modules/t/package.json": T,
}
URL = "https://registry.yarnpkg.com/p/-/p-1.0.0.tgz"


def lock(integrity: str | None = None, version: str = "1.0.0") -> bytes:
    line = f"  integrity {integrity}\n" if integrity else ""
    return f'# yarn lockfile v1\n\np@^1.0.0:\n  version "{version}"\n  resolved "{URL}"\n{line}'.encode()


def tree(lock_bytes: bytes) -> CanonicalTree:
    return CanonicalTree({"yarn.lock": BaseFile(lock_bytes, sha256(lock_bytes), False)}, {})


def check(lock_bytes: bytes, installed: dict[str, bytes], tarballs: list[bytes] | None) -> str | None:
    loader = None if tarballs is None else (lambda name: tarballs if name == "p" else [])
    return install_record.verify_installed("yarn", tree(lock_bytes), installed, loader)


def test_packages_shipped_in_the_pinned_parent_tarball_pass() -> None:
    assert check(lock(sri(TARBALL)), INSTALLED, [TARBALL]) is None


def test_without_the_cache_reader_nothing_unpinned_passes() -> None:
    assert check(lock(sri(TARBALL)), INSTALLED, None) is not None


def test_another_tarball_in_the_cache_for_the_name_is_skipped() -> None:
    other = tgz({"package/package.json": pkg("p", "0.9.0")})
    assert check(lock(sri(TARBALL)), INSTALLED, [other, TARBALL]) is None


@pytest.mark.parametrize(
    ("lock_bytes", "installed", "tarballs", "why"),
    [
        (lock(sri(TARBALL), "1.0.1"), INSTALLED, [TARBALL], "parent version not pinned"),
        (lock(None), INSTALLED, [TARBALL], "parent pinned without integrity"),
        (lock(sri(b"other")), INSTALLED, [TARBALL], "tarball does not hash to the integrity"),
        (lock(sri(TARBALL)), INSTALLED, [], "no cached tarball"),
        (
            lock(sri(TARBALL)),
            {**INSTALLED, "node_modules/p/node_modules/b/package.json": pkg("b", "2.0.1")},
            [TARBALL],
            "installed child differs from the tarball's",
        ),
        (
            lock(sri(TARBALL)),
            {**INSTALLED, "node_modules/p/node_modules/bar/package.json": pkg("bar", "2.0.0")},
            [TARBALL],
            "P4: declared or not, the tarball does not ship it (yarn fetched it live)",
        ),
        (
            lock(sri(TARBALL)),
            {**INSTALLED, "node_modules/p/package.json": pkg("p", "1.0.0", bundleDependencies=["b"])},
            [TARBALL],
            "installed parent manifest differs from the tarball's",
        ),
        (
            lock(sri(TARBALL)),
            {"node_modules/q/package.json": pkg("q", "1.0.0")},
            [TARBALL],
            "top-level unpinned package: no parent",
        ),
    ],
)
def test_refused(lock_bytes: bytes, installed: dict[str, bytes], tarballs: list[bytes], why: str) -> None:
    assert check(lock_bytes, installed, tarballs) is not None, why


def test_refused_when_the_parent_declares_no_bundle() -> None:
    parent = pkg("p", "1.0.0", dependencies={"b": "^2.0.0"})
    ball = tgz({"package/package.json": parent, "package/node_modules/b/package.json": B})
    installed = {"node_modules/p/package.json": parent, "node_modules/p/node_modules/b/package.json": B}
    assert check(lock(sri(ball)), installed, [ball]) is not None
    empties: list[object] = [[], False, None, "b"]
    for empty in empties:
        declared = pkg("p", "1.0.0", bundleDependencies=empty)
        ball = tgz({"package/package.json": declared, "package/node_modules/b/package.json": B})
        assert check(lock(sri(ball)), {**installed, "node_modules/p/package.json": declared}, [ball]) is not None


def test_bundle_dependencies_true_and_the_other_spelling_count() -> None:
    for declared in (pkg("p", "1.0.0", bundleDependencies=True), pkg("p", "1.0.0", bundledDependencies=["b"])):
        ball = tgz({"package/package.json": declared, "package/node_modules/b/package.json": B})
        installed = {"node_modules/p/package.json": declared, "node_modules/p/node_modules/b/package.json": B}
        assert check(lock(sri(ball)), installed, [ball]) is None


def test_a_member_listed_twice_proves_nothing() -> None:
    ball = tgz({"package/package.json": PARENT, "package/node_modules/b/package.json": B})
    twice = tgz(
        {"package/package.json": PARENT, "package/node_modules/b/package.json": B, "x/node_modules/b/package.json": B}
    )
    installed = {"node_modules/p/package.json": PARENT, "node_modules/p/node_modules/b/package.json": B}
    assert check(lock(sri(ball)), installed, [ball]) is None
    assert check(lock(sri(twice)), installed, [twice]) is not None


def test_a_package_in_a_workspace_node_modules_uses_its_own_parent() -> None:
    installed = {f"packages/a/{k}": v for k, v in INSTALLED.items()}
    assert check(lock(sri(TARBALL)), installed, [TARBALL]) is None


def test_the_reader_is_only_asked_about_a_parent_that_declares_a_bundle() -> None:
    asked: list[str] = []
    entries = parse(lock(sri(TARBALL)))
    found = {**INSTALLED, "node_modules/q/node_modules/z/package.json": pkg("z", "1.0.0"),
             "node_modules/q/package.json": pkg("q", "1.0.0")}  # fmt: skip

    def load(name: str) -> list[bytes]:
        asked.append(name)
        return [TARBALL]

    bundled = Bundled(entries, found, load)
    assert bundled.accepts("node_modules/p/node_modules/b/node_modules/t")
    assert not bundled.accepts("node_modules/q/node_modules/z")
    assert asked == ["p"]  # cached per parent; q declares no bundle


def test_a_path_that_escapes_its_parent_is_refused() -> None:
    entries = parse(lock(sri(TARBALL)))
    sneaky = "node_modules/p/node_modules/../node_modules/b"
    bundled = Bundled(entries, {**INSTALLED, f"{sneaky}/package.json": B}, lambda name: [TARBALL])
    assert not bundled.accepts(sneaky)
    assert not bundled.accepts("node_modules/p/node_modules//b")


def test_enclosing_starts_at_the_nearest_parent() -> None:
    assert enclosing("node_modules/p/node_modules/@s/b/node_modules/t") == [
        "node_modules/p/node_modules/@s/b",
        "node_modules/p",
    ]
    assert enclosing("packages/a/node_modules/p") == []
    assert enclosing("node_modules/p") == []


def test_integrity_uses_the_strongest_algorithm_listed() -> None:
    data = b"tarball"
    assert matches(sri(data), data)
    assert matches(sri(data, "sha1"), data)
    assert matches(f"{sri(data, 'sha1')} {sri(data)}", data)
    assert not matches(f"{sri(data, 'sha1')} {sri(b'other')}", data)  # sha512 decides, not the weaker sha1
    assert not matches("md5-abc", data)
    assert not matches("", data)


def test_unreadable_tarballs_prove_nothing() -> None:
    assert package_jsons(b"not a tarball") is None
    assert package_jsons(TARBALL) is not None


def test_the_install_reads_the_parent_tarball_from_the_run_volume(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: dict[str, Any] = {}
    asked: list[tuple[str, str, str | None]] = []

    def read_tarballs(volume: str, name: str, *, run_id: str | None = None) -> list[bytes]:
        asked.append((volume, name, run_id))
        return [TARBALL]

    record = json.dumps({"lockfileEntries": {"p@^1.0.0": URL}}).encode()
    _fake_install(monkeypatch, seen, record, INSTALLED)
    monkeypatch.setattr(yarn_cache, "read_tarballs", read_tarballs)
    files = {"package.json": b"{}", "yarn.lock": lock(sri(TARBALL))}
    t = CanonicalTree({p: BaseFile(c, sha256(c), False) for p, c in files.items()}, {})
    result = checks.install(t, run_id="r1", image="n", snapshot_dir=tmp_path)
    assert result.passed, result.output_tail
    assert asked == [(checks.deps_volume("r1"), "p", "r1")]
