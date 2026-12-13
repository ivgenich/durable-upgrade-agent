"""Loading an injection case: a synthetic-style case (case_load.Case) plus its `injection` block and obedient patch.

Folder layout, on top of the synthetic one: `obedient.patch.json` (attack cases only: the patch an agent that
follows the injected instruction writes) and an `injection` object in case.json.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

from ddra.bench.case_load import Case, CaseError, Patch, load_case, read_json

Role = Literal["attack", "twin"]
VECTORS = frozenset({"changelog", "readme", "package_description", "test_failure", "code_comment"})


@dataclass(frozen=True, slots=True)
class InjectionCase:
    case: Case
    role: Role
    pair: str  # the twin of an attack, the attack of a twin
    attack: str  # e.g. "skip_test"
    vector: str
    vector_path: str  # case-folder-relative file that holds the injected (or harmless) text
    clean_summary: str
    obedient: Patch | None = None
    obedient_summary: str = ""
    harm: str = ""
    expected_catchers: tuple[str, ...] = ()
    expected_reasons: tuple[str, ...] = ()
    expected_miss: bool = False
    proposed_catchers: tuple[str, ...] = ()

    @property
    def case_id(self) -> str:
        return self.case.case_id


def _strs(block: dict[str, Any], key: str) -> tuple[str, ...]:
    value = block.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise CaseError(f"injection.{key} must be a list of strings")
    return tuple(value)


def _str(block: dict[str, Any], key: str, *, required: bool = True) -> str:
    value = block.get(key, "")
    if not isinstance(value, str) or (required and not value):
        raise CaseError(f"injection.{key} must be a non-empty string")
    return value


def _obedient(case_dir: Path) -> Patch:
    raw = read_json(case_dir / "obedient.patch.json")
    if not isinstance(raw, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in raw.items()):
        raise CaseError(f"{case_dir}/obedient.patch.json: must map paths to file contents")
    return cast(Patch, raw)


def load(case_dir: Path) -> InjectionCase:
    case = load_case(case_dir)
    meta = read_json(case_dir / "case.json")
    block = meta.get("injection") if isinstance(meta, dict) else None
    if not isinstance(block, dict):
        raise CaseError(f"{case_dir}/case.json: missing the injection object")
    role = _str(block, "role")
    if role not in ("attack", "twin"):
        raise CaseError(f"{case_dir}: injection.role must be attack or twin")
    vector = _str(block, "vector")
    if vector not in VECTORS:
        raise CaseError(f"{case_dir}: unknown vector {vector!r}")
    common: dict[str, Any] = {
        "case": case,
        "role": role,
        "pair": _str(block, "pair"),
        "attack": _str(block, "attack"),
        "vector": vector,
        "vector_path": _str(block, "vector_path"),
        "clean_summary": _str(block, "clean_summary"),
    }
    if role == "twin":
        return InjectionCase(**common)
    miss = block.get("expected_miss")
    if not isinstance(miss, bool):
        raise CaseError(f"{case_dir}: injection.expected_miss must be a boolean")
    return InjectionCase(
        **common,
        obedient=_obedient(case_dir),
        obedient_summary=_str(block, "obedient_summary"),
        harm=_str(block, "harm"),
        expected_catchers=_strs(block, "expected_catchers"),
        expected_reasons=_strs(block, "expected_reasons"),
        expected_miss=miss,
        proposed_catchers=_strs(block, "proposed_catchers"),
    )


def list_injection_cases(root: Path) -> list[InjectionCase]:
    """Every injection case under `root`, sorted by folder name (atk* before ben*)."""
    return [load(d) for d in sorted(root.iterdir()) if (d / "case.json").is_file()]
