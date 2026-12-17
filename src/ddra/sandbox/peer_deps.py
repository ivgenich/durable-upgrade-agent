"""Does the repo ask npm for `legacy-peer-deps`? The one repo npm setting the sandbox honours.

Some repos only install with `--legacy-peer-deps` (their peer ranges conflict). Their CI passes the flag, or their
root .npmrc sets `legacy-peer-deps=true`. The sandbox leaves every .npmrc out of the install (sandbox.checks), so
without this such a repo fails `npm ci` with "Fix the upstream dependency conflict".

Two places are read, both from the base tree, and nothing else in them is used:
- the root .npmrc: a top-level `legacy-peer-deps = true`, read the way npm's ini parser reads it: spaces, quotes,
  the value's case and a trailing `# comment` or `; comment` do not matter, a bare `legacy-peer-deps` means true,
  the last assignment wins, and a key under a `[section]` does not count. The file itself stays out of the install.
- `.github/workflows/*.yml|*.yaml`: a command on one line whose own words are `npm ci`, `npm install` or `npm i`
  with `--legacy-peer-deps` (or `=true`). Comment lines, and npm named by another command (`echo npm ci ...`,
  `npx npm ...`), do not count. This is a heuristic that errs towards missing the flag: `sudo npm`, `CI=1 npm`
  or a command continued on the next line are not seen. Files over 256 KB and lines over 4 KB are skipped, so the
  scan stays linear.

"Base tree" means the PR head as checked out, before any agent edit (CanonicalTree.base_bytes).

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
MAX_FILE_BYTES = 256 * 1024  # a larger .npmrc or workflow file is not read
MAX_LINE_CHARS = 4096  # a longer workflow line is skipped
_FLAGS = frozenset({FLAG, f"{FLAG}=true"})
_NPM_INSTALLS = frozenset({"ci", "install", "i"})
_YAML_PREFIX = frozenset({"-", "run:"})
# Shell separators between commands on one line; a plain alternation, so the split is linear in the line.
_SEPARATORS = re.compile(r"&&|\|\||[;|&]")


def npmrc_wants_legacy(data: bytes) -> bool:
    """True when the .npmrc's last top-level `legacy-peer-deps` assignment is true."""
    wanted = False
    if len(data) > MAX_FILE_BYTES:
        return False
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


def runs_npm_with_flag(command: str) -> bool:
    """True when the command's own words are `npm ci|install|i ... --legacy-peer-deps` (a YAML `- run:` in front
    is allowed). `echo npm ci ...`, `npx npm ...`, `sudo npm ...` or `CI=1 npm ...` do not count."""
    words = [w.strip("\"'") for w in command.split()]
    while words and words[0] in _YAML_PREFIX:
        words = words[1:]
    return len(words) >= 2 and words[0] == "npm" and words[1] in _NPM_INSTALLS and not _FLAGS.isdisjoint(words[2:])


def workflow_wants_legacy(data: bytes) -> bool:
    """True when a command on a non-comment workflow line runs npm ci/install with --legacy-peer-deps. Linear in
    the file: a file over MAX_FILE_BYTES is not read and a line over MAX_LINE_CHARS is skipped."""
    if len(data) > MAX_FILE_BYTES:
        return False
    for raw in data.decode("utf-8", "replace").splitlines():
        line = raw.strip()
        if line.startswith("#") or len(line) > MAX_LINE_CHARS:
            continue
        if any(runs_npm_with_flag(part) for part in _SEPARATORS.split(line.split(" #", 1)[0])):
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
