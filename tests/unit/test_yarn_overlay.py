"""yarn v1: a pinned copy unpacked on top of a bundled folder (shadow web-threeds#46) passes only when every added
file is in the tarball yarn.lock pins for the parent's own range, and every bundled file is unchanged."""

from collections.abc import Callable

import pytest

from ddra.sandbox import install_record, yarn_bundled
from ddra.sandbox.tarball_files import OTHER
from tests.unit.test_yarn_bundled import pkg, sha, sri, tgz, tree

PARENT = pkg("p", "1.0.0", bundleDependencies=["b"], dependencies={"b": "^2.0.0"})
BUNDLED_B = pkg("b", "2.0.0")
P_BALL = tgz({
    "package/package.json": PARENT,
    "package/node_modules/b/package.json": BUNDLED_B,
    "package/node_modules/b/index.js": b"bundled code",
})  # fmt: skip
B_BALL = tgz({
    "package/package.json": pkg("b", "2.0.1"),
    "package/index.js": b"2.0.1 code",
    "package/index.d.ts": b"types",
    "package/readme.md": b"readme",
})  # fmt: skip
INSTALLED = {"node_modules/p/package.json": PARENT, "node_modules/p/node_modules/b/package.json": BUNDLED_B}
# What yarn 1.22 leaves: the bundled files as they were, plus the files only the pinned 2.0.1 has.
ON_DISK = {
    "node_modules/b/package.json": sha(BUNDLED_B),
    "node_modules/b/index.js": sha(b"bundled code"),
    "node_modules/b/index.d.ts": sha(b"types"),
    "node_modules/b/readme.md": sha(b"readme"),
}


def lock(b_spec: str = "b@^2.0.0", b_integrity: str | None = None) -> bytes:
    integrity = b_integrity if b_integrity is not None else sri(B_BALL)
    return (
        "# yarn lockfile v1\n\n"
        f'p@^1.0.0:\n  version "1.0.0"\n  resolved "https://registry.yarnpkg.com/p/-/p-1.0.0.tgz"\n'
        f'  integrity {sri(P_BALL)}\n  dependencies:\n    b "^2.0.0"\n\n'
        f'"{b_spec}":\n  version "2.0.1"\n  resolved "https://registry.yarnpkg.com/b/-/b-2.0.1.tgz"\n'
        f"  integrity {integrity}\n"
    ).encode()


class Reader:
    def __init__(self, files: dict[str, str], balls: dict[str, bytes] | None = None) -> None:
        self.on_disk = files
        self.balls = balls if balls is not None else {"p": P_BALL, "b": B_BALL}
        self.asked: list[str] = []

    def tarball(self, name: str, wanted: Callable[[bytes], bool]) -> bytes | None:
        self.asked.append(name)
        ball = self.balls.get(name)
        return ball if ball is not None and wanted(ball) else None

    def files(self, package_key: str) -> dict[str, str] | None:
        return self.on_disk


def check(files: dict[str, str], lock_bytes: bytes | None = None, installed: dict[str, bytes] | None = None,
          balls: dict[str, bytes] | None = None) -> str | None:  # fmt: skip
    reader = Reader(files, balls)
    return install_record.verify_installed("yarn", tree(lock_bytes or lock()), installed or INSTALLED, reader)


def test_the_pinned_copy_files_added_to_the_bundled_folder_pass() -> None:
    assert check(ON_DISK) is None


def test_the_bundled_files_alone_still_pass_without_reading_the_pinned_copy() -> None:
    bundled_only = {k: v for k, v in ON_DISK.items() if k.endswith(("package.json", "index.js"))}
    reader = Reader(bundled_only)
    assert install_record.verify_installed("yarn", tree(lock()), INSTALLED, reader) is None
    assert reader.asked == ["p"]


@pytest.mark.parametrize(
    ("files", "why"),
    [
        ({**ON_DISK, "node_modules/b/evil.js": sha(b"pwn")}, "a file in no pinned tarball"),
        ({**ON_DISK, "node_modules/b/index.d.ts": sha(b"other types")}, "an added file that differs from the pin"),
        ({**ON_DISK, "node_modules/b/index.js": sha(b"2.0.1 code")}, "a bundled file replaced by the pinned one"),
        ({k: v for k, v in ON_DISK.items() if k != "node_modules/b/index.js"}, "a bundled file missing"),
        ({**ON_DISK, "node_modules/b/lib": OTHER}, "a link"),
    ],
)
def test_files_not_from_a_pinned_tarball_are_refused(files: dict[str, str], why: str) -> None:
    assert check(files) is not None, why


def test_a_version_yarn_lock_does_not_give_for_the_parent_range_is_refused() -> None:
    """2.0.1 is pinned, but for `b@2.0.1`, not for the parent's `^2.0.0`: yarn would not unpack it there."""
    assert check(ON_DISK, lock(b_spec="b@2.0.1")) is not None


def test_a_cached_tarball_that_does_not_hash_to_the_pin_proves_nothing() -> None:
    assert check(ON_DISK, lock(b_integrity=sri(b"another tarball"))) is not None
    assert check(ON_DISK, balls={"p": P_BALL}) is not None  # no cached copy at all


def test_a_parent_that_does_not_depend_on_the_package_gets_no_overlay() -> None:
    parent = pkg("p", "1.0.0", bundleDependencies=["b"])
    ball = tgz({"package/package.json": parent, "package/node_modules/b/package.json": BUNDLED_B,
                "package/node_modules/b/index.js": b"bundled code"})  # fmt: skip
    text = lock().decode().replace(sri(P_BALL), sri(ball))
    installed = {**INSTALLED, "node_modules/p/package.json": parent}
    assert check(ON_DISK, text.encode(), installed, {"p": ball, "b": B_BALL}) is not None


def test_only_a_package_right_under_the_parent_gets_an_overlay() -> None:
    parent = pkg("p", "1.0.0", bundleDependencies=["a"], dependencies={"b": "^2.0.0"})
    ball = tgz({
        "package/package.json": parent,
        "package/node_modules/a/package.json": pkg("a", "1.0.0"),
        "package/node_modules/a/node_modules/b/package.json": BUNDLED_B,
        "package/node_modules/a/node_modules/b/index.js": b"bundled code",
    })  # fmt: skip
    deeper = {k.replace("node_modules/b/", "node_modules/a/node_modules/b/"): v for k, v in ON_DISK.items()}
    files = {**deeper, "node_modules/a/package.json": sha(pkg("a", "1.0.0"))}
    installed = {
        "node_modules/p/package.json": parent,
        "node_modules/p/node_modules/a/package.json": pkg("a", "1.0.0"),
        "node_modules/p/node_modules/a/node_modules/b/package.json": BUNDLED_B,
    }
    text = lock().decode().replace(sri(P_BALL), sri(ball))
    assert check(files, text.encode(), installed, {"p": ball, "b": B_BALL}) is not None


def test_pinned_copies_read_back_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(yarn_bundled, "MAX_PINNED_COPIES", 0)
    assert check(ON_DISK) is not None
