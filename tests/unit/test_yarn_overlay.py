"""yarn v1: a pinned copy unpacked on top of a bundled folder (shadow web-threeds#46) passes only when every added
file is in the tarball yarn.lock pins for the parent's own range, and every bundled file is unchanged."""

import io
import tarfile
from collections.abc import Callable

import pytest

from ddra.sandbox import install_record, yarn_bundled, yarn_overlay
from ddra.sandbox.tarball_files import OTHER
from ddra.security.yarn_lock import parse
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
    keys = ", ".join(f'"{spec.strip()}"' for spec in b_spec.split(","))
    return (
        "# yarn lockfile v1\n\n"
        f'p@^1.0.0:\n  version "1.0.0"\n  resolved "https://registry.yarnpkg.com/p/-/p-1.0.0.tgz"\n'
        f'  integrity {sri(P_BALL)}\n  dependencies:\n    b "^2.0.0"\n\n'
        f"{keys}:\n"
        f'  version "2.0.1"\n  resolved "https://registry.yarnpkg.com/b/-/b-2.0.1.tgz"\n'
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


def _with_parent(parent: bytes, extra_lock: str = "", b_spec: str = "b@^2.0.0") -> tuple[bytes, dict[str, bytes]]:
    """(yarn.lock, installed) for a parent manifest of the test's own; the tarball holds the same bundled b."""
    ball = tgz({"package/package.json": parent, "package/node_modules/b/package.json": BUNDLED_B,
                "package/node_modules/b/index.js": b"bundled code"})  # fmt: skip
    text = lock(b_spec).decode().replace(sri(P_BALL), sri(ball)) + extra_lock
    return text.encode(), {**INSTALLED, "node_modules/p/package.json": parent, "__ball__": ball}


def _run(parent: bytes, extra_lock: str = "", b_spec: str = "b@^2.0.0", b_ball: bytes = B_BALL,
         files: dict[str, str] = ON_DISK) -> str | None:  # fmt: skip
    lock_bytes, installed = _with_parent(parent, extra_lock, b_spec)
    ball = installed.pop("__ball__")
    return check(files, lock_bytes, installed, {"p": ball, "b": b_ball})


def test_one_entry_for_both_ranges_still_passes() -> None:
    """The control for the next test: the same parent with one range, and an entry that names both ranges."""
    parent = pkg("p", "1.0.0", bundleDependencies=["b"], dependencies={"b": "^2.0.0"})
    assert _run(parent, b_spec="b@^2.0.0, b@^2.0.1") is None


def test_two_different_ranges_for_the_package_are_refused() -> None:
    """dependencies and optionalDependencies disagree: which one yarn used is not known, so nothing passes, even
    though one yarn.lock entry covers both ranges."""
    parent = pkg("p", "1.0.0", bundleDependencies=["b"], dependencies={"b": "^2.0.0"},
                 optionalDependencies={"b": "^2.0.1"})  # fmt: skip
    assert _run(parent, b_spec="b@^2.0.0, b@^2.0.1") is not None


def test_a_range_two_yarn_lock_entries_name_is_refused() -> None:
    """yarn.lock names the parent's range in two entries; the one listed earlier is the real pin."""
    parent = pkg("p", "1.0.0", bundleDependencies=["b"], dependencies={"b": "^2.0.0"})
    second = '\n"b@^2.0.0", "b@9":\n  version "9.0.0"\n  resolved "https://registry.yarnpkg.com/b/-/b-9.0.0.tgz"\n'
    second += f"  integrity {sri(b'nine')}\n"
    assert _run(parent) is None  # control: one entry
    assert _run(parent, extra_lock=second) is not None


def test_a_link_in_the_pinned_tarball_is_no_proof_for_a_link_on_disk() -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = pkg("b", "2.0.1")
        info = tarfile.TarInfo("package/package.json")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
        link = tarfile.TarInfo("package/index.d.ts")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        tar.addfile(link)
    linked = buf.getvalue()
    files = {**{k: v for k, v in ON_DISK.items() if "readme" not in k}, "node_modules/b/index.d.ts": OTHER}
    lock_bytes = lock(b_integrity=sri(linked))
    assert check(files, lock_bytes, INSTALLED, {"p": P_BALL, "b": linked}) is not None


def test_depth_alone_refuses_a_package_below_a_bundled_package() -> None:
    """The parent's package.json names the nested path itself, and yarn.lock and the cache have a copy for it: only
    the rule that the package sits right under the parent refuses it."""
    nested = "a/node_modules/b"
    parent = pkg("p", "1.0.0", bundleDependencies=["a"], dependencies={nested: "^2.0.0"})
    ball = tgz({
        "package/package.json": parent,
        "package/node_modules/a/package.json": pkg("a", "1.0.0"),
        "package/node_modules/a/node_modules/b/package.json": BUNDLED_B,
        "package/node_modules/a/node_modules/b/index.js": b"bundled code",
    })  # fmt: skip
    files = {k.replace("node_modules/b/", "node_modules/a/node_modules/b/"): v for k, v in ON_DISK.items()}
    files["node_modules/a/package.json"] = sha(pkg("a", "1.0.0"))
    installed = {
        "node_modules/p/package.json": parent,
        "node_modules/p/node_modules/a/package.json": pkg("a", "1.0.0"),
        "node_modules/p/node_modules/a/node_modules/b/package.json": BUNDLED_B,
    }
    text = lock(b_spec=f"{nested}@^2.0.0").decode().replace(sri(P_BALL), sri(ball))
    assert check(files, text.encode(), installed, {"p": ball, nested: B_BALL}) is not None


def test_cap_and_missing_copy_say_different_things(monkeypatch: pytest.MonkeyPatch) -> None:
    missing = check(ON_DISK, balls={"p": P_BALL})
    assert missing is not None
    assert "no cached tarball for b matches yarn.lock's integrity for b@^2.0.0" in missing
    monkeypatch.setattr(yarn_bundled, "MAX_PINNED_COPIES", 0)
    capped = check(ON_DISK)
    assert capped is not None
    assert "more than 0 pinned copies over bundled folders; not read" in capped
    assert "no cached tarball" not in capped


def test_only_the_hashes_of_the_added_files_are_kept() -> None:
    entry = next(e for e in parse(lock()).values() if "b@^2.0.0" in e.specifiers)
    kept = yarn_overlay.pinned_files(Reader(ON_DISK), "b", entry, keep={"index.d.ts", "nothing-here"})
    assert kept == {"index.d.ts": sha(b"types")}
