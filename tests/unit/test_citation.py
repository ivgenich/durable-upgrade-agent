"""CITATION.cff: its top-level keys are there, and its version, license and abstract match the project's own.

The schema itself is checked with `uvx cffconvert --validate` (docs/RELEASES.md, "Release checklist"). This test
reads only top-level scalars and the folded abstract, with no YAML library.
"""

import re
import tomllib
from pathlib import Path
from typing import Any

from ddra.bench.site.render import PITCH

ROOT = Path(__file__).resolve().parents[2]


def _top_level() -> dict[str, str]:
    """Top-level `key: value` pairs; a `>-` block is folded into one line, as YAML does."""
    found: dict[str, str] = {}
    key = ""
    for line in (ROOT / "CITATION.cff").read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or not line.strip():
            continue
        if m := re.fullmatch(r"([a-z-]+):\s*(.*)", line):
            key, value = m.group(1), m.group(2).strip()
            found[key] = "" if value == ">-" else value.strip('"')
        elif line.startswith("  ") and key == "abstract":
            found[key] = f"{found[key]} {line.strip()}".strip()
    return found


def _project() -> dict[str, Any]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert isinstance(project, dict)
    return project


def test_citation_has_the_cff_1_2_0_keys() -> None:
    data = _top_level()
    assert data["cff-version"] == "1.2.0"
    for key in ("message", "title", "authors", "repository-code", "license", "version", "date-released"):
        assert key in data, key
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["date-released"])


def test_citation_version_and_license_match_pyproject() -> None:
    data, project = _top_level(), _project()
    assert data["version"] == project["version"]
    assert data["license"] == project["license"]


def test_citation_abstract_is_the_pitch() -> None:
    assert _top_level()["abstract"] == PITCH
