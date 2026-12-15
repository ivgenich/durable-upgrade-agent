"""Which kind of Python project a base tree is, read from its root files. Pure: no I/O, nothing runs.

  uv.lock at the root                                -> uv   (`uv sync --frozen`)
  requirements*.txt at the root, every line `==`     -> pip  (`pip install --only-binary=:all:`)
  poetry.lock, Pipfile(.lock), pdm.lock              -> lockfile_unsupported
  package.json and a Python manifest at the root     -> mixed_ecosystem
  no root manifest, but one further down             -> project_in_subdirectory
  pyproject.toml / setup.py / setup.cfg only          -> no_python_lockfile (ranges, nothing pinned)
  requires-python that no pinned image fits          -> unsupported_python

None means "not a Python project" (the npm path decides). The supported Python versions are the pinned images
(ecosystems.python.images); the lowest version that requires-python allows is chosen. `.python-version` is ignored,
like every other piece of repository configuration that could start a download.
"""

import posixpath
import re
import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Literal

from ddra.ecosystems.python import repo_config
from ddra.ecosystems.python import requirements as reqs
from ddra.ecosystems.python.images import DEFAULT_PYTHON, PYTHON_IMAGES, SUPPORTED
from ddra.security.reasons import Reason

UV_LOCK = "uv.lock"
PYPROJECT = "pyproject.toml"
UNSUPPORTED_LOCKS = {"poetry.lock": "poetry", "pipfile.lock": "pipenv", "pipfile": "pipenv", "pdm.lock": "pdm"}
OTHER_MANIFESTS = ("setup.py", "setup.cfg")
REQUIREMENTS = re.compile(r"^(?:[a-z0-9_.-]*[-_])?requirements(?:[-_.][a-z0-9_.-]*)?\.txt$")
# Optional-dependency extras and dependency groups that hold what tests need, installed when the project declares them.
TEST_SETS = ("dev", "test", "tests", "testing")
MAX_NESTED_DEPTH = 3
_CLAUSE = re.compile(r"^(~=|===|==|!=|<=|>=|<|>)\s*([0-9]+(?:\.[0-9]+)*)(\.\*)?$")


@dataclass(frozen=True)
class Layout:
    kind: Literal["uv", "pip"]
    python: str  # "3.12": a key of images.PYTHON_IMAGES
    requirement_files: tuple[str, ...] = ()  # pip: root requirement files, installed together
    hashed: bool = False  # pip: every requirement line carries --hash
    extras: tuple[str, ...] = ()  # uv: --extra for each
    groups: tuple[str, ...] = ()  # uv: --group for each
    constraint_files: tuple[str, ...] = ()  # pip, from .github/ddra.toml: -c for each (version pins only)
    test_argv: tuple[str, ...] = ()  # from .github/ddra.toml; empty = `python -m pytest -q`
    configured: bool = False  # read from .github/ddra.toml (base branch), not detected
    included: tuple[str, ...] = ()  # pip: files reached through -r / -c (not named above): installed too
    included_constraints: tuple[str, ...] = ()  # those of them pip reads as constraints (reached through -c)
    hash_mode: bool = False  # pip: some requirement line has a --hash (pip then checks hashes for all of them)

    @property
    def install_inputs(self) -> tuple[str, ...]:
        """The files the install reads: a bump anywhere else is outside the tested environment."""
        if self.kind == "uv":
            return ("uv.lock",)
        return (*self.requirement_files, *self.constraint_files, *self.included)

    @property
    def constraint_inputs(self) -> tuple[str, ...]:
        return (*self.constraint_files, *self.included_constraints)


@dataclass(frozen=True)
class Refusal:
    code: Reason
    detail: str


def is_requirements(name: str) -> bool:
    return bool(REQUIREMENTS.fullmatch(name.casefold()))


def _toml(data: bytes | None) -> dict[str, Any]:
    if not data:
        return {}
    try:
        return tomllib.loads(data.decode("utf-8"))
    except tomllib.TOMLDecodeError, UnicodeDecodeError:
        return {}


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(p) for p in text.split("."))


def _clause_ok(op: str, want: str, star: bool, have: tuple[int, int, int]) -> bool:
    w = _version(want)
    if star:  # ==3.11.* / !=3.11.*: a prefix match (PEP 440); other operators take no wildcard
        prefix = have[: len(w)] == w
        return prefix if op in ("==", "===") else not prefix if op == "!=" else False
    padded = (*w, 0, 0, 0)[:3]
    match op:
        case ">=":
            return have >= padded
        case ">":
            return have > padded
        case "<=":
            return have <= padded
        case "<":
            return have < padded
        case "==" | "===":
            return have == padded
        case "!=":
            return have != padded
        case _:  # ~=: at least this version, same release series (drop the last part)
            return have >= padded and have[: len(w) - 1] == w[:-1]


def fits(spec: str, have: tuple[int, int, int]) -> bool | None:
    """Whether Python `have` satisfies a requires-python specifier; None when the specifier is not understood."""
    clauses = [c.strip() for c in spec.split(",") if c.strip()]
    ok = True
    for clause in clauses:
        m = _CLAUSE.fullmatch(clause)
        if m is None:
            return None
        ok = ok and _clause_ok(m[1], m[2], bool(m[3]), have)
    return ok


def choose_python(spec: str | None) -> str | Refusal:
    if not spec:
        return DEFAULT_PYTHON
    for minor in SUPPORTED:
        verdict = fits(spec, PYTHON_IMAGES[minor].full)
        if verdict is None:
            return Refusal(Reason.UNSUPPORTED_PYTHON, f"requires-python {spec!r} is not a specifier we read")
        if verdict:
            return minor
    return Refusal(Reason.UNSUPPORTED_PYTHON, f"requires-python {spec!r} fits none of {', '.join(SUPPORTED)}")


def _python_spec(pyproject: dict[str, Any], uv_lock: dict[str, Any]) -> str | None:
    project = pyproject.get("project")
    spec = project.get("requires-python") if isinstance(project, dict) else None
    if not isinstance(spec, str):
        spec = uv_lock.get("requires-python")
    return spec if isinstance(spec, str) else None


def _declared(table: object) -> tuple[str, ...]:
    return tuple(s for s in TEST_SETS if isinstance(table, dict) and s in table)


def _uv_sources(lock: dict[str, Any]) -> Refusal | None:
    """The whole lock, not only what a PR changed: any package that is not from PyPI (a workspace member, a path,
    an editable, git, a URL) is refused. uv builds workspace members even with --no-build, and a member is
    repository code. The root project (virtual or editable at ".") is skipped by the install, never built."""
    packages = lock.get("package", [])
    for entry in packages if isinstance(packages, list) else []:
        source = entry.get("source") if isinstance(entry, dict) else None
        if source in ({"virtual": "."}, {"editable": "."}) or source == {"registry": "https://pypi.org/simple"}:
            continue
        name = entry.get("name", "?") if isinstance(entry, dict) else "?"
        return Refusal(Reason.NON_REGISTRY_RESOLVED, f"uv.lock: {name} comes from {source!r}, not PyPI")
    return None


def _uv(pyproject: dict[str, Any], lock: dict[str, Any]) -> Layout | Refusal:
    if refused := _uv_sources(lock):
        return refused
    python = choose_python(_python_spec(pyproject, lock))
    if isinstance(python, Refusal):
        return python
    project = pyproject.get("project")
    extras = _declared(project.get("optional-dependencies") if isinstance(project, dict) else None)
    return Layout("uv", python, extras=extras, groups=_declared(pyproject.get("dependency-groups")))


@dataclass(frozen=True)
class Audit:
    hashed: bool  # every requirement line has a --hash
    hash_mode: bool  # some requirement line has one
    included: tuple[str, ...]  # files reached through -r / -c, beyond the ones named
    included_constraints: tuple[str, ...]


def audit_requirements(
    read: Callable[[str], bytes | None], names: Iterable[str], constraints: Iterable[str] = ()
) -> Refusal | Audit:
    """Every line of every file pip would read, base and head alike (the whole file is installed, not only what
    a PR changed). Allowed: `name==version` with optional extras, markers and `--hash`, and `-r` / `-c` naming
    another file of the repository (relative to the including file, as pip reads it), which is read the same
    way. Anything else is refused before any install: `-e`, a URL, a path or VCS requirement, and every other
    option (`--no-binary` in a file overrides our `--only-binary`, `--find-links` / `--no-index` install from the
    tree, `--index-url` points elsewhere). As in pip, a file reached through `-c` is read as constraints and one
    reached through `-r` as requirements, whatever included it. Constraints need no hash."""
    hashed, hash_mode = True, False
    named = [*names]
    todo = [(n, False) for n in named] + [(c, True) for c in constraints]
    named += [c for c, is_c in todo if is_c]
    seen: dict[str, bool] = {}
    while todo:
        name, is_constraint = todo.pop(0)
        if name in seen:
            continue
        seen[name] = is_constraint
        data = read(name) if repo_config.safe(name) else None
        if data is None or len(seen) > 50:
            return Refusal(Reason.REQUIREMENTS_OPTION_REFUSED, f"{name}: not a file of the repository (or too many)")
        text = reqs.decode(data)
        if text is None:
            return Refusal(Reason.REQUIREMENTS_ENCODING, f"{name}: a BOM, a coding declaration or bytes not UTF-8")
        for line in reqs.parse(text):
            where = f"{name}: {line.line[:120]!r}"
            if isinstance(line, reqs.OptionLine):
                if line.option not in reqs.INCLUDE_OPTIONS or line.value.startswith("/") or not line.value:
                    return Refusal(Reason.REQUIREMENTS_OPTION_REFUSED, f"{where}: only -r/-c of a repository file")
                target = posixpath.normpath(posixpath.join(posixpath.dirname(name), line.value))
                todo.append((target, line.option in ("-c", "--constraint")))
                continue
            if line.direct:
                return Refusal(Reason.REQUIREMENTS_OPTION_REFUSED, f"{where}: a URL, path or VCS requirement")
            if line.version is None:
                return Refusal(Reason.REQUIREMENTS_UNPINNED, f"{where} is not pinned with ==")
            if not is_constraint:
                hashed = hashed and bool(line.hashes)
                hash_mode = hash_mode or bool(line.hashes)
    extra = [n for n in seen if n not in named]
    return Audit(hashed, hash_mode, tuple(extra), tuple(n for n in extra if seen[n]))


def _pip(files: Mapping[str, bytes], names: list[str], pyproject: dict[str, Any]) -> Layout | Refusal:
    audit = audit_requirements(files.get, names)
    if isinstance(audit, Refusal):
        return audit
    python = choose_python(_python_spec(pyproject, {}))
    if isinstance(python, Refusal):
        return python
    return Layout(
        "pip",
        python,
        requirement_files=tuple(names),
        hashed=audit.hashed,
        included=audit.included,
        included_constraints=audit.included_constraints,
        hash_mode=audit.hash_mode,
    )


def _nested(paths: Iterable[str]) -> str | None:
    """The first Python manifest below the root (at most MAX_NESTED_DEPTH folders down), if any."""
    for path in sorted(paths):
        parts = PurePosixPath(path).parts
        if not 1 < len(parts) <= MAX_NESTED_DEPTH + 1 or any(p in ("node_modules", ".git", ".venv") for p in parts):
            continue
        name = parts[-1].casefold()
        if name in (UV_LOCK, PYPROJECT, *UNSUPPORTED_LOCKS, *OTHER_MANIFESTS) or is_requirements(name):
            return path
    return None


def _configured(cfg: repo_config.RepoConfig, pyproject: dict[str, Any], read: repo_config.Reader) -> Layout | Refusal:
    python = cfg.python or choose_python(_python_spec(pyproject, _toml(read(UV_LOCK)) if cfg.uv_lock else {}))
    if isinstance(python, Refusal):
        return python
    if cfg.uv_lock:
        if refused := _uv_sources(_toml(read(UV_LOCK))):
            return refused
        return Layout("uv", python, extras=cfg.extras, groups=cfg.groups, test_argv=cfg.test_argv, configured=True)
    audit = audit_requirements(read, cfg.requirements, cfg.constraints)
    if isinstance(audit, Refusal):
        return audit
    return Layout(
        "pip",
        python,
        requirement_files=cfg.requirements,
        hashed=audit.hashed,
        constraint_files=cfg.constraints,
        test_argv=cfg.test_argv,
        configured=True,
        included=audit.included,
        included_constraints=audit.included_constraints,
        hash_mode=audit.hash_mode,
    )


def detect(
    root_files: Mapping[str, bytes], all_paths: Iterable[str] = (), read: repo_config.Reader | None = None
) -> Layout | Refusal | None:
    """`root_files`: the files at the repo root (name -> bytes). `all_paths`: every repo path (subfolder check).
    `read(path)`: any base-tree file, for `.github/ddra.toml` and the files it names (None: no config is read)."""
    names = {n.casefold(): n for n in root_files}
    pyproject = _toml(root_files.get(names.get(PYPROJECT, ""), b""))
    config = read(repo_config.CONFIG_PATH) if read is not None else None
    if read is not None and config is not None and "package.json" not in names:
        try:
            cfg = repo_config.parse(config, read)
        except repo_config.ConfigError as exc:
            return Refusal(Reason.REPO_CONFIG_INVALID, f"{repo_config.CONFIG_PATH}: {exc}")
        return _configured(cfg, pyproject, read)
    req_names = sorted(n for k, n in names.items() if is_requirements(k))
    locks = sorted(UNSUPPORTED_LOCKS[k] for k in names if k in UNSUPPORTED_LOCKS)
    has_python_deps = bool(req_names or locks or UV_LOCK in names or isinstance(pyproject.get("project"), dict))
    if "package.json" in names:
        if has_python_deps:
            python_names = (n for k, n in names.items() if k in UNSUPPORTED_LOCKS or k in (UV_LOCK, PYPROJECT))
            found = ", ".join(sorted({*req_names, *python_names}))
            return Refusal(Reason.MIXED_ECOSYSTEM, f"package.json and Python manifests ({found}) at the root")
        return None
    if not has_python_deps and not any(k in names for k in OTHER_MANIFESTS):
        nested = _nested(all_paths)
        if nested is None:
            return None
        return Refusal(Reason.PROJECT_IN_SUBDIRECTORY, f"{nested}: only a project at the repository root is supported")
    if locks:
        return Refusal(Reason.LOCKFILE_UNSUPPORTED, f"{', '.join(dict.fromkeys(locks))} lockfile: only uv.lock is read")
    if UV_LOCK in names:
        return _uv(pyproject, _toml(root_files[names[UV_LOCK]]))
    if req_names:
        return _pip(root_files, req_names, pyproject)
    return Refusal(Reason.NO_PYTHON_LOCKFILE, "no uv.lock and no pinned requirements file: versions are ranges")
