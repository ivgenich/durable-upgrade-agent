"""Second pass, per PR that survived the search screen: the bump diff, the fix diff and the project's package.json.

Pure functions over REST data (compare files, decoded package.json). The bump must change one npm or yarn lockfile
and package.json files inside its project (several in a workspace) and nothing else; the fix is split by
files.split_fix; package.json must have a `test` script
that looks offline.
"""

import json
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from ddra.bench.real.mined.files import Changed
from ddra.bench.real.scope import inside

LOCKS = {"package-lock.json": "npm", "yarn.lock": "yarn"}
OTHER_LOCKS = frozenset({"pnpm-lock.yaml", "npm-shrinkwrap.json", "bun.lockb", "bun.lock"})
# Test tooling that needs a browser, a database, Docker or a network service: such suites cannot run offline here.
NOT_OFFLINE = (
    "karma", "cypress", "playwright", "puppeteer", "testcontainers", "docker", "wdio", "webdriverio", "selenium",
    "start-server-and-test", "electron", "detox", "mongodb-memory-server", "redis-memory-server", "nightwatch",
    "@web/test-runner", "jest-puppeteer", "testem",
)  # fmt: skip
# Native addons that only work after their install script runs; the sandbox installs with --ignore-scripts.
NEEDS_INSTALL_SCRIPT = frozenset(
    {"better-sqlite3", "sqlite3", "sharp", "bcrypt", "canvas", "node-pty", "argon2", "re2", "leveldown", "zeromq"}
)
NPM_DEFAULT_TEST = "no test specified"


@dataclass(frozen=True, slots=True)
class BumpShape:
    lockfile: str  # npm | yarn
    project_dir: str
    manifest_patch: str


def changed(files: list[dict[str, Any]]) -> list[Changed]:
    out = []
    for f in files:
        status = str(f.get("status", ""))
        out.append(Changed(str(f.get("filename", "")), status))
        if status == "renamed" and f.get("previous_filename"):
            out.append(Changed(str(f["previous_filename"]), "removed"))
    return out


def bump_shape(files: list[dict[str, Any]]) -> BumpShape | str:
    """The bump's lockfile kind and project folder, or why the bump does not fit."""
    names = [str(f.get("filename", "")) for f in files]
    if other := [n for n in names if PurePosixPath(n).name in OTHER_LOCKS]:
        return f"bump changes {other[0]}"
    locks = [n for n in names if PurePosixPath(n).name in LOCKS]
    if len(locks) != 1:
        return f"bump changes {len(locks)} npm/yarn lockfiles"
    folder = PurePosixPath(locks[0]).parent.as_posix()
    project = "" if folder == "." else folder
    manifests = [n for n in names if PurePosixPath(n).name == "package.json" and inside(n, project)]
    if extra := [n for n in names if n != locks[0] and n not in manifests]:
        return f"bump changes more than package.json files and the lockfile: {extra[:3]}"
    patch = "\n".join(str(f.get("patch", "")) for f in files if f.get("filename") in manifests)  # workspaces: several
    return BumpShape(LOCKS[PurePosixPath(locks[0]).name], project, patch)


def package_problems(package_json: str) -> tuple[str, str]:
    """(problem, test script): why the project's package.json rules it out ("" if it does not)."""
    try:
        data = json.loads(package_json)
    except json.JSONDecodeError:
        return "package.json is not JSON", ""
    if not isinstance(data, dict):
        return "package.json is not an object", ""
    test = str((data.get("scripts") or {}).get("test") or "")
    if not test or NPM_DEFAULT_TEST in test:
        return "no test script", test
    pm = str(data.get("packageManager") or "")
    if pm.startswith("pnpm") or pm.startswith("bun") or (pm.startswith("yarn@") and not pm.startswith("yarn@1.")):
        return f"packageManager {pm}", test
    deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
    if native := sorted(NEEDS_INSTALL_SCRIPT & set(deps)):
        return f"native addon needs its install script: {native[:3]}", test
    haystack = " ".join([test, *deps])
    if hits := [t for t in NOT_OFFLINE if t in haystack]:
        return f"tests may need a browser, database or service: {hits[:3]}", test
    return "", test


def engines_node(package_json: str) -> str:
    try:
        data = json.loads(package_json)
    except json.JSONDecodeError:
        return ""
    engines = data.get("engines") if isinstance(data, dict) else None
    return str(engines.get("node") or "") if isinstance(engines, dict) else ""
