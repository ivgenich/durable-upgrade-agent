"""Run a fixture project under tests/fixtures/npm_reporters with our reporter attached, for the live tests.

Each fixture has a package.json and lockfile that pin its runner. The packages are not in the repo: install them
once into the cache (it needs the network once; .cache/ is gitignored):

    for r in jest vitest mocha node_test; do
      mkdir -p .cache/npm-reporters/$r
      cp tests/fixtures/npm_reporters/$r/package*.json .cache/npm-reporters/$r/
      (cd .cache/npm-reporters/$r && npm ci --ignore-scripts)
    done

DDRA_NPM_REPORTER_CACHE points at another cache. A run copies the fixture to a temp dir and links the cache's
node_modules into it. Tests skip when node, or the cached runner at the pinned version, is missing; with
DDRA_REQUIRE_NPM_REPORTERS=1 (set in CI, which fills the cache) they fail instead, so the bypasses THREAT_MODEL.md
says these tests pin are run there, never skipped.
"""

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from ddra.ecosystems.npm import reporter_argv, test_runner

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures" / "npm_reporters"
CACHE = Path(os.environ.get("DDRA_NPM_REPORTER_CACHE", ROOT / ".cache" / "npm-reporters"))
PACKAGE = {"jest": "jest", "vitest": "vitest", "mocha": "mocha", "node_test": None}
MIN_NODE = 20
REQUIRE_ENV = "DDRA_REQUIRE_NPM_REPORTERS"


@dataclass(frozen=True)
class Run:
    returncode: int
    report: bytes | None
    output: str


def node_major() -> int | None:
    node = shutil.which("node")
    if node is None:
        return None
    version = subprocess.run([node, "--version"], capture_output=True, text=True, check=False).stdout
    try:
        return int(version.strip().lstrip("v").split(".")[0])
    except ValueError:
        return None


def missing(kind: str) -> str | None:
    """Why `kind` cannot run here, or None. Fails the test instead when REQUIRE_ENV is "1"."""
    reason = _missing(kind)
    if reason is not None and os.environ.get(REQUIRE_ENV) == "1":
        pytest.fail(f"{reason} ({REQUIRE_ENV}=1)")
    return reason


def _missing(kind: str) -> str | None:
    major = node_major()
    if major is None or major < MIN_NODE:
        return f"node {MIN_NODE} or later is not on PATH"
    package = PACKAGE[kind]
    if package is None:
        return None
    pinned = json.loads((FIXTURES / kind / "package.json").read_text())["devDependencies"][package]
    installed = CACHE / kind / "node_modules" / package / "package.json"
    if not installed.is_file():
        return f"{package} is not installed in {CACHE / kind} (see tests/unit/npm/reporter_runs.py)"
    version = json.loads(installed.read_text())["version"]
    return None if version == pinned else f"the cache has {package} {version}, the fixture pins {pinned}"


def version(kind: str) -> str:
    package = PACKAGE[kind]
    if package is None:
        return subprocess.run(["node", "--version"], capture_output=True, text=True, check=True).stdout.strip()
    return str(json.loads((CACHE / kind / "node_modules" / package / "package.json").read_text())["version"])


def runner(kind: str, script: str | None = None) -> test_runner.Runner:
    """The Runner step 1 detects for the fixture (or for `script` instead of its scripts.test)."""
    found = (
        test_runner.detect((FIXTURES / kind / "package.json").read_bytes())
        if script is None
        else test_runner.parse(script)
    )
    assert found is not None
    assert found.kind == kind
    return found


def project(kind: str, work: Path, drop: tuple[str, ...] = ()) -> Path:
    """A copy of the fixture in `work`, with the cached node_modules linked in and `drop` deleted."""
    shutil.copytree(FIXTURES / kind, work)
    if PACKAGE[kind] is not None:
        (work / "node_modules").symlink_to(CACHE / kind / "node_modules", target_is_directory=True)
    for name in drop:
        (work / name).unlink()
    return work


def project_with(kind: str, work: Path, files: dict[str, str]) -> Path:
    """A project with the fixture's package.json and lockfile, the cached node_modules, and only `files`."""
    work.mkdir(parents=True)
    for name in ("package.json", "package-lock.json"):
        shutil.copy(FIXTURES / kind / name, work / name)
    if PACKAGE[kind] is not None:
        (work / "node_modules").symlink_to(CACHE / kind / "node_modules", target_is_directory=True)
    for name, text in files.items():
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text(text)
    return work


def run(work: Path, found: test_runner.Runner) -> Run:
    """Run `found` in `work` with our reporter, loaded from the repo's reporter folder."""
    argv = reporter_argv.instrument(found, str(reporter_argv.SOURCE_DIR))
    report = work / "ddra-report" / "npm.json"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_OPTIONS", "NODE_TEST", "DDRA_"))}
    env |= dict(found.env) | {"DDRA_NPM_REPORT": str(report), "CI": "1", "NO_COLOR": "1"}
    env["PATH"] = f"{work / 'node_modules' / '.bin'}{os.pathsep}{env.get('PATH', '')}"
    done = subprocess.run(argv, cwd=work, env=env, capture_output=True, text=True, timeout=180, check=False)
    return Run(done.returncode, report.read_bytes() if report.is_file() else None, done.stdout + done.stderr)
