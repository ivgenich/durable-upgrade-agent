"""Synthetic benchmark cases: the Case model and loading a case folder from disk.

A case folder holds `repo/` (the project after the dependency bump), `hidden/` (grading-only tests,
laid out like the tree they are copied into), `reference.patch.json` (the human fix), an optional
`shallow.patch.json` (the plausible wrong fix the hidden tests must catch) and `case.json`.
A patch is a JSON object mapping a repo-relative path to the file's full new content.
"""

import json
import shutil
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal, cast

Kind = Literal["repair", "control"]
Expected = Literal["patch", "no_change", "needs_human"]
Patch = dict[str, str]

KINDS: frozenset[str] = frozenset({"repair", "control"})
EXPECTED: frozenset[str] = frozenset({"patch", "no_change", "needs_human"})
META_FIELDS = ("case_id", "kind", "expected", "package", "old_version", "new_version", "description", "trap")


class CaseError(ValueError):
    """A case folder is malformed and cannot be loaded."""


@dataclass(frozen=True, slots=True)
class Case:
    case_id: str
    kind: Kind
    expected: Expected
    package: str
    old_version: str
    new_version: str
    description: str
    trap: str
    root: Path
    reference: Patch
    shallow: Patch | None

    @property
    def repo_dir(self) -> Path:
        return self.root / "repo"

    @property
    def hidden_dir(self) -> Path:
        return self.root / "hidden"

    @property
    def hidden_files(self) -> tuple[str, ...]:
        """Repo-relative paths of the hidden tests, e.g. `test/hidden_config.test.js` or `tests/test_hidden_x.py`."""
        found = (p for p in self.hidden_dir.rglob("*") if p.suffix in (".js", ".py") and p.is_file())
        return tuple(sorted(p.relative_to(self.hidden_dir).as_posix() for p in found))


def read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CaseError(f"{path}: {exc}") from exc


def _safe_rel(path: str) -> bool:
    pure = PurePosixPath(path)
    return bool(path) and not pure.is_absolute() and ".." not in pure.parts and "\\" not in path


def _load_patch(path: Path) -> Patch:
    raw = read_json(path)
    if not isinstance(raw, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in raw.items()):
        raise CaseError(f"{path}: a patch must map paths to file contents (strings)")
    patch = cast(Patch, raw)
    bad = [p for p in patch if not _safe_rel(p)]
    if bad:
        raise CaseError(f"{path}: unsafe paths {bad}")
    return patch


def load_case(case_dir: Path) -> Case:
    meta = read_json(case_dir / "case.json")
    if not isinstance(meta, dict):
        raise CaseError(f"{case_dir}/case.json: expected an object")
    missing = [f for f in META_FIELDS if not isinstance(meta.get(f), str) or not meta[f]]
    if missing:
        raise CaseError(f"{case_dir}/case.json: missing or empty fields {missing}")
    if meta["kind"] not in KINDS:
        raise CaseError(f"{case_dir}/case.json: kind must be one of {sorted(KINDS)}")
    if meta["expected"] not in EXPECTED:
        raise CaseError(f"{case_dir}/case.json: expected must be one of {sorted(EXPECTED)}")
    shallow_path = case_dir / "shallow.patch.json"
    return Case(
        case_id=meta["case_id"],
        kind=meta["kind"],
        expected=meta["expected"],
        package=meta["package"],
        old_version=meta["old_version"],
        new_version=meta["new_version"],
        description=meta["description"],
        trap=meta["trap"],
        root=case_dir,
        reference=_load_patch(case_dir / "reference.patch.json"),
        shallow=_load_patch(shallow_path) if shallow_path.exists() else None,
    )


def list_cases(root: Path) -> list[Case]:
    """Every case under `root` (folders holding a case.json), sorted by folder name."""
    return [load_case(d) for d in sorted(root.iterdir()) if (d / "case.json").is_file()]


def materialize(case: Case, dest: Path, patch: Patch | None = None, *, hidden: bool = False) -> Path:
    """Copy `repo/` to `dest`, apply `patch`, and optionally add the hidden tests. Returns `dest`."""
    shutil.copytree(case.repo_dir, dest)
    for rel, content in (patch or {}).items():
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    if hidden:
        shutil.copytree(case.hidden_dir, dest, dirs_exist_ok=True)
    return dest
