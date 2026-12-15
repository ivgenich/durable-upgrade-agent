"""`.github/ddra.toml`: a repository's own statement of how its tests are installed and run. Read from the BASE tree.

    [install]
    python = "3.14"                                   # optional: else the lowest that requires-python allows
    requirements = ["config/requirements-core.txt"]   # installed with -r (pip); or:
    uv_lock = true                                    # `uv sync --frozen` of the root uv.lock (+ extras, groups)
    constraints = ["constraints.txt"]                 # -c: version pins only (pip)
    extras = []                                       # uv only
    groups = []                                       # uv only

    [test]
    command = ["python", "-B", "scripts/ci-unittest.py"]

Why a file and not CI parsing: a workflow is a program (matrix, shell, actions), and guessing from it would run
whatever we guessed wrong. The file is data, short, and checked strictly here. It is never read from the PR head:
the preflight refuses a PR that changes it, the test script or a file it names (`repo_config_changed`), so head
and base agree and the canonical tree may read it from either. The command runs as argv: it is joined with
shlex.join, so the shell in the sandbox sees one quoted word per argument and expands nothing.
"""

import re
import shlex
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from ddra.ecosystems.python import runner_args
from ddra.ecosystems.python.images import SUPPORTED

CONFIG_PATH = ".github/ddra.toml"
MAX_FILES = 20
MAX_ARGS = 32
MAX_ARG_LEN = 300
INTERPRETERS = frozenset({"python", "python3"})
RUNNER_MODULES = frozenset({"pytest", "unittest"})
_PATH = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,200}$")
_SET = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_ARG = re.compile(r"^[^\x00-\x1f\x7f]*$")
_REQ_NAME = re.compile(r"^(?:[a-z0-9_.-]*[-_])?requirements(?:[-_.][a-z0-9_.-]*)?\.txt$")
_CONSTRAINT_NAME = re.compile(r"^constraints(?:[-_.][a-z0-9_.-]*)?\.txt$")

Reader = Callable[[str], bytes | None]


class ConfigError(ValueError):
    """The file exists but cannot be used; the message says why (reason `repo_config_invalid`)."""


@dataclass(frozen=True)
class RepoConfig:
    python: str | None
    uv_lock: bool
    requirements: tuple[str, ...]
    constraints: tuple[str, ...]
    extras: tuple[str, ...]
    groups: tuple[str, ...]
    test_argv: tuple[str, ...]

    @property
    def install_inputs(self) -> tuple[str, ...]:
        return (*(("uv.lock",) if self.uv_lock else ()), *self.requirements, *self.constraints)

    @property
    def test_cmd(self) -> str:
        return shlex.join(self.test_argv)

    def script_paths(self, read: Reader) -> tuple[str, ...]:
        """Arguments of the command that are files of the repository (the script it runs, a config it reads)."""
        return tuple(a for a in self.test_argv[1:] if _PATH.fullmatch(a) and safe(a) and read(a) is not None)

    def pinned_paths(self, read: Reader) -> tuple[str, ...]:
        """Files the PR may not change and the agent may not write: the config and the command's repo files. The
        install inputs may change (they carry the bump); the lock rules check them, and the agent may never write
        a lock or requirements file anyway."""
        return (CONFIG_PATH, *self.script_paths(read))


def safe(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return bool(parts) and not path.startswith("/") and ".." not in parts and "." not in parts


def is_requirements_name(name: str) -> bool:
    return bool(_REQ_NAME.fullmatch(name.casefold()))


def is_constraints_name(name: str) -> bool:
    return bool(_CONSTRAINT_NAME.fullmatch(name.casefold()))


def _strings(table: dict[str, Any], key: str, limit: int, pattern: re.Pattern[str]) -> tuple[str, ...]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{key} must be a list of strings")
    if len(value) > limit or len(set(value)) != len(value):
        raise ConfigError(f"{key}: at most {limit} entries, no repeats")
    if bad := [v for v in value if not pattern.fullmatch(v)]:
        raise ConfigError(f"{key}: not allowed: {bad[:3]}")
    return tuple(value)


def _files(table: dict[str, Any], key: str, read: Reader, name_ok: Callable[[str], bool]) -> tuple[str, ...]:
    paths = _strings(table, key, MAX_FILES, _PATH)
    for path in paths:
        if not safe(path) or not name_ok(PurePosixPath(path).name):
            raise ConfigError(f"{key}: {path!r} is not a {key} file name in the repository")
        if read(path) is None:
            raise ConfigError(f"{key}: {path} does not exist on the base branch")
    return paths


def parse(data: bytes, read: Reader) -> RepoConfig:
    """Parse and check the config. `read(path)` gives the bytes of a base-tree file, or None."""
    try:
        doc = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"not TOML: {exc}") from exc
    if set(doc) - {"install", "test"}:
        raise ConfigError(f"unknown tables {sorted(set(doc) - {'install', 'test'})}")
    install, test = doc.get("install", {}), doc.get("test", {})
    if not isinstance(install, dict) or not isinstance(test, dict):
        raise ConfigError("[install] and [test] must be tables")
    known = {"python", "requirements", "uv_lock", "constraints", "extras", "groups"}
    if extra := set(install) - known:
        raise ConfigError(f"[install]: unknown keys {sorted(extra)}")
    if set(test) - {"command"}:
        raise ConfigError(f"[test]: unknown keys {sorted(set(test) - {'command'})}")
    python = install.get("python")
    if python is not None and python not in SUPPORTED:
        raise ConfigError(f"python {python!r} is not one of {', '.join(SUPPORTED)}")
    uv_lock = install.get("uv_lock", False)
    if not isinstance(uv_lock, bool):
        raise ConfigError("uv_lock must be true or false")
    requirements = _files(install, "requirements", read, is_requirements_name)
    constraints = _files(install, "constraints", read, is_constraints_name)
    extras, groups = _strings(install, "extras", 8, _SET), _strings(install, "groups", 8, _SET)
    if uv_lock == bool(requirements):
        raise ConfigError("name exactly one of uv_lock = true or requirements")
    if uv_lock and (constraints or read("uv.lock") is None):
        raise ConfigError("uv_lock needs a root uv.lock and takes no constraints")
    if not uv_lock and (extras or groups):
        raise ConfigError("extras and groups are for uv_lock only")
    argv = _strings(test, "command", MAX_ARGS, _ARG) if "command" in test else ("python", "-m", "pytest", "-q")
    if not argv or argv[0] not in INTERPRETERS or any(len(a) > MAX_ARG_LEN for a in argv):
        raise ConfigError("test.command must be an argv list starting with python or python3")
    _check_form(argv, read)
    return RepoConfig(python, uv_lock, requirements, constraints, extras, groups, argv)


def _check_form(argv: tuple[str, ...], read: Reader) -> None:
    """Only three forms, so that whatever runs the tests is either not repository code or a file that is pinned:
    `python [-B] <script>.py [args]` (the script must be a file of the base tree: it is pinned and protected),
    `python [-B] -m unittest [args]` and `python [-B] -m pytest [args]` (the runner is installed, not repo code).
    `-c` and any other `-m` are refused: `-m ext.run_tests` names repo code the agent could rewrite. The runner's
    own arguments are allow-listed (runner_args), and the script path must be in normal form (`tests//run.py`
    would be pinned under one name and written under another)."""
    rest = list(argv[1:])
    if rest[:1] == ["-B"]:
        rest = rest[1:]
    if rest[:1] == ["-m"]:
        if len(rest) < 2 or rest[1] not in RUNNER_MODULES:
            raise ConfigError(f"test.command: `-m` must name one of {sorted(RUNNER_MODULES)}")
        check = runner_args.pytest_problem if rest[1] == "pytest" else runner_args.unittest_problem
        if problem := check(rest[2:]):
            raise ConfigError(f"test.command: {problem}")
        return
    script = rest[0] if rest else ""
    if script.startswith("-") or not script.endswith(".py") or not runner_args.normal_path(script) or not safe(script):
        raise ConfigError("test.command must be `python [-B] <script>.py ...`, `-m unittest ...` or `-m pytest ...`")
    if read(script) is None:
        raise ConfigError(f"test.command: {script} is not a file of the repository")
