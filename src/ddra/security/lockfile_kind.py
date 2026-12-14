"""Which installer a project needs, from the lockfiles at its root. Pure: the sandbox and the preflight share it.

npm:  package-lock.json or npm-shrinkwrap.json, and no yarn.lock.
yarn: a yarn v1 yarn.lock ("# yarn lockfile v1"), and no npm lockfile.
none: no lockfile at all (npm, as before: `npm ci` then fails on its own).
Everything else is unsupported and goes to a human: both an npm lockfile and a yarn.lock (which one would the
install read?), a Yarn Berry lockfile (another format and another installer), any pnpm-lock.yaml, and a lockfile
that is a symlink or a folder.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

PACKAGE_LOCK = "package-lock.json"
SHRINKWRAP = "npm-shrinkwrap.json"
NPM_LOCKS = (PACKAGE_LOCK, SHRINKWRAP)
YARN_LOCK = "yarn.lock"
PNPM_LOCK = "pnpm-lock.yaml"
LOCK_NAMES = (*NPM_LOCKS, YARN_LOCK, PNPM_LOCK)

Kind = Literal["npm", "yarn", "none"]
YarnFormat = Literal["v1", "berry", "unknown"]
_BERRY = re.compile(rb"^__metadata:[ \t]*\r?$", re.MULTILINE)
_V1 = re.compile(rb"^# yarn lockfile v1[ \t]*\r?$", re.MULTILINE)


@dataclass(frozen=True)
class Detected:
    kind: Kind | None  # None: unsupported, and `detail` says why
    detail: str = ""

    @property
    def lockfile(self) -> str:
        """The lockfile the install and the gates read for this kind."""
        return YARN_LOCK if self.kind == "yarn" else PACKAGE_LOCK


def yarn_format(data: bytes) -> YarnFormat:
    """yarn v1 writes a `# yarn lockfile v1` header; Berry writes a `__metadata:` block."""
    if _BERRY.search(data):
        return "berry"
    return "v1" if _V1.search(data) else "unknown"


def detect(locks: Mapping[str, bytes | None]) -> Detected:
    """`locks`: the lockfiles at the project root, by name; None for one that is there but not a regular file."""
    present = {name: data for name, data in locks.items() if name in LOCK_NAMES}
    if odd := sorted(name for name, data in present.items() if data is None):
        return Detected(None, f"{', '.join(odd)}: not a regular file")
    if PNPM_LOCK in present:
        return Detected(None, f"{PNPM_LOCK} present: pnpm projects are not supported")
    npm = [name for name in NPM_LOCKS if name in present]
    yarn = present.get(YARN_LOCK)
    if npm and yarn is not None:
        return Detected(None, f"both {', '.join(npm)} and {YARN_LOCK}: unclear which one the install reads")
    if yarn is not None:
        fmt = yarn_format(yarn)
        if fmt == "berry":
            return Detected(None, f"{YARN_LOCK} is a Yarn Berry (v2+) lockfile: only yarn v1 is supported")
        if fmt == "unknown":
            return Detected(None, f"{YARN_LOCK} has no '# yarn lockfile v1' header")
        return Detected("yarn")
    return Detected("npm") if npm else Detected("none")


def detect_dir(root: Path) -> Detected:
    """`detect` for a checkout on disk. Links are not followed: a symlinked lockfile is unsupported."""
    locks: dict[str, bytes | None] = {}
    for name in LOCK_NAMES:
        path = root / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            locks[name] = None
        elif path.is_file():
            locks[name] = path.read_bytes()
    return detect(locks)
