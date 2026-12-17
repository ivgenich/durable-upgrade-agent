"""Does the repo ask npm for `legacy-peer-deps`? The one repo npm setting the sandbox honours.

Some repos only install with `--legacy-peer-deps` (their peer ranges conflict). Their CI passes the flag, or their
root .npmrc sets `legacy-peer-deps=true`. The sandbox leaves every .npmrc out of the install (sandbox.checks), so
without this such a repo fails `npm ci` with "Fix the upstream dependency conflict".

Two places are read, both from the base tree, and nothing else in them is used:
- the root .npmrc: a top-level `legacy-peer-deps = true`, read the way npm's ini parser reads it: spaces, quotes,
  the value's case and a trailing `# comment` or `; comment` do not matter, a bare `legacy-peer-deps` means true,
  the last assignment wins, and a key under a `[section]` does not count. The file itself stays out of the install.
- `.github/workflows/*.yml|*.yaml`: a line that runs `npm ci`, `npm install` or `npm i` with `--legacy-peer-deps`
  (or `--legacy-peer-deps=true`). Comment lines do not count.

The flag only changes how npm treats peer dependencies when it checks the lockfile against package.json. It adds
no registry, host, credential or script. What npm installs still comes from package-lock.json, and
sandbox.install_record still checks it (docs/THREAT_MODEL.md).
"""

import re

from ddra.sandbox.canonical_tree import CanonicalTree

FLAG = "--legacy-peer-deps"
NPMRC = ".npmrc"
WORKFLOWS_DIR = ".github/workflows/"
_KEY = "legacy-peer-deps"
_QUOTES = "\"'"
# `npm ci`, `npm install` or `npm i` (not pnpm, not an npm-something tool), then the flag later on the same line.
_CI_LINE = re.compile(
    r"(?<![\w./-])npm\s+(?:ci|install|i)(?![\w-])[^\n]*?(?<![\w-])--legacy-peer-deps(?:=true)?(?![\w=-])",
    re.IGNORECASE,
)


def npmrc_wants_legacy(data: bytes) -> bool:
    """True when the .npmrc's last top-level `legacy-peer-deps` assignment is true."""
    wanted = False
    for raw in data.decode("utf-8", "replace").lstrip("﻿").splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("["):
            break  # a section: what follows is not a top-level key
        key, sep, value = line.partition("=")
        if key.strip() != _KEY:
            continue
        wanted = not sep or _ini_value(value).casefold() == "true"
    return wanted


def _ini_value(raw: str) -> str:
    """The value as npm's ini parser sees it: quotes removed, or an unquoted value cut at `#` or `;`."""
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in _QUOTES:
        return value[1:-1]
    return re.split(r"[#;]", value, maxsplit=1)[0].strip()


def workflow_wants_legacy(data: bytes) -> bool:
    """True when a non-comment line of the workflow runs npm ci/install with --legacy-peer-deps."""
    for raw in data.decode("utf-8", "replace").splitlines():
        line = raw.strip()
        if line.startswith("#"):
            continue
        if _CI_LINE.search(line.split(" #", 1)[0]):
            return True
    return False


def wants_legacy(tree: CanonicalTree) -> bool:
    """The repo's root .npmrc or one of its CI workflows asks for --legacy-peer-deps (base files only)."""
    npmrc = tree.base_bytes(NPMRC)  # None for a symlink: links are never read
    if npmrc is not None and npmrc_wants_legacy(npmrc):
        return True
    for path in tree.list_files():
        if not path.startswith(WORKFLOWS_DIR) or "/" in path[len(WORKFLOWS_DIR) :]:
            continue
        if not path.endswith((".yml", ".yaml")):
            continue
        data = tree.base_bytes(path)
        if data is not None and workflow_wants_legacy(data):
            return True
    return False
