"""The install command for a tree: `npm ci` or yarn v1, picked from the lockfiles at its root (lockfile_kind).

Both get the same isolation, applied by checks.install: the repo's .npmrc, .yarnrc, .yarnrc.yml and .yarnclean are
left out of the install volume, the container is the hardened one, and its only way out is the run's allowlisting
proxy. `--ignore-scripts` does not stop every script: both npm and yarn run a git dependency's `prepare` to build
it, and yarn v1 `--frozen-lockfile` resolves a range declared only in a workspace package.json at install time.
So the preflight refuses any non-registry range and (yarn) any range yarn.lock does not hold, in every manifest
(security.declared_deps), and after the install sandbox.install_record checks what was installed against the lock.

npm: user and global config point at paths that cannot exist, so only npm's defaults apply. One repo setting is
honoured: when the root .npmrc or a CI workflow asks for `--legacy-peer-deps` (sandbox.peer_deps), `npm ci` gets
that flag (NPM_LEGACY). The .npmrc itself still stays out of the install.
yarn: v1 has no setting that points its rc files elsewhere (`--use-yarnrc` with a missing path crashes), so it runs
with `--no-default-rc`, which stops it reading any .yarnrc or .npmrc: in the repo, its parent folders, HOME, and the
global ones. That also stops a .yarnrc `yarn-path` from running a file of the repo in place of yarn. The yarn is
the 1.22 the pinned node image ships in /opt (the official node images bundle it); the script refuses any other
major version, and corepack is never enabled, so nothing downloads a package manager at run time. Its cache goes
to the run's deps volume (`/sandbox/.yarn-cache`), removed with the volume. `--ignore-engines` gives yarn npm's
behaviour: `npm ci` only warns when the image's node is outside a package's `engines`, yarn v1 stops (a PR that
changes the project's own `engines` still goes to a human: security.scripts_check).
"""

from dataclasses import dataclass
from typing import Literal

from ddra.sandbox import peer_deps
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import VOLUME_MOUNT
from ddra.security.lockfile_kind import LOCK_NAMES, detect

NPM_CMD = "npm ci --ignore-scripts --no-audit --no-fund --userconfig=/ddra-none/user-npmrc"
# Paths that cannot exist (read-only root fs): npm skips a missing config file. /dev/null for both is refused by npm 11
# ("double-loading config"), so user and global must be different paths.
NPM_ENV = (
    ("npm_config_userconfig", "/ddra-none/user-npmrc"),
    ("npm_config_globalconfig", "/ddra-none/global-npmrc"),
)
YARN_CACHE = f"{VOLUME_MOUNT}/.yarn-cache"
YARN_INSTALL = (
    "yarn install --frozen-lockfile --ignore-scripts --non-interactive --no-progress --no-default-rc"
    f" --ignore-engines --cache-folder {YARN_CACHE}"
)
YARN_CMD = (
    'v="$(yarn --no-default-rc --version)" || exit 1; case "$v" in 1.*) ;;'
    ' *) echo "ddra: the image has yarn $v, not yarn 1" >&2; exit 1 ;; esac; ' + YARN_INSTALL
)
# Corepack is never enabled; if a shim reached it anyway, it must not fetch a package manager.
YARN_ENV = (*NPM_ENV, ("COREPACK_ENABLE_NETWORK", "0"), ("COREPACK_ENABLE_DOWNLOAD_PROMPT", "0"))


class UnsupportedLockfileError(ValueError):
    """The tree's lockfiles need an installer the sandbox does not run (pnpm, Yarn Berry, both npm and yarn)."""


@dataclass(frozen=True)
class Installer:
    kind: Literal["npm", "yarn"]
    command: str
    env: tuple[tuple[str, str], ...]


NPM = Installer("npm", NPM_CMD, NPM_ENV)
NPM_LEGACY = Installer("npm", f"{NPM_CMD} {peer_deps.FLAG}", NPM_ENV)
YARN = Installer("yarn", YARN_CMD, YARN_ENV)


def for_tree(tree: CanonicalTree) -> Installer:
    """yarn for a yarn v1 project, npm for an npm project or one without a lockfile; anything else raises.
    npm gets --legacy-peer-deps when the repo asks for it (sandbox.peer_deps); yarn v1 does not install peers."""
    locks: dict[str, bytes | None] = {}
    for name in LOCK_NAMES:
        if tree.is_base_link(name):
            locks[name] = None
        elif (data := tree.base_bytes(name)) is not None:
            locks[name] = data
    detected = detect(locks)
    if detected.kind is None:
        raise UnsupportedLockfileError(detected.detail)
    if detected.kind == "yarn":
        return YARN
    return NPM_LEGACY if peer_deps.wants_legacy(tree) else NPM
