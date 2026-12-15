"""Which packages a bump PR upgrades, read from its lockfiles instead of its (free-text) title.

A package counts if its version differs between the base and head lockfile, either as a direct dependency of the
root project (`packages[""]` dependencies/devDependencies/optionalDependencies, the declared range) or as the
top-level install `packages["node_modules/<name>"]` (the resolved version). Names that are not valid npm package
names, and versions that are not semver, are dropped. Never raises: an unreadable lockfile gives no bumps.
"""

import json
from typing import Any

from ddra.security.npm_names import valid_name, valid_version
from ddra.security.risk_rules import Bump

DEP_FIELDS = ("dependencies", "devDependencies", "optionalDependencies")
_PREFIX = "node_modules/"


def _packages(data: bytes) -> dict[str, Any]:
    try:
        doc = json.loads(data)
    except ValueError, UnicodeDecodeError:
        return {}
    packages = doc.get("packages") if isinstance(doc, dict) else None
    return packages if isinstance(packages, dict) else {}


def declared_in(root: object) -> dict[str, str]:
    """The declared ranges of a package.json object (dependencies, devDependencies, optionalDependencies)."""
    out: dict[str, str] = {}
    if isinstance(root, dict):
        for field in DEP_FIELDS:
            deps = root.get(field)
            if isinstance(deps, dict):
                out.update({k: v for k, v in deps.items() if isinstance(k, str) and isinstance(v, str)})
    return out


def _declared(packages: dict[str, Any]) -> dict[str, str]:
    return declared_in(packages.get(""))


def _installed(packages: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, entry in packages.items():
        if not isinstance(key, str) or not key.startswith(_PREFIX) or not isinstance(entry, dict):
            continue
        name = key.removeprefix(_PREFIX)
        version = entry.get("version")
        if _PREFIX in name or not isinstance(version, str):
            continue  # nested installs belong to other packages, not to this PR's bump
        out[name] = version
    return out


def clean_range(spec: str) -> str:
    return spec.strip().lstrip("^~=").strip()


def bumps_from_lockfiles(base_lock: bytes, head_lock: bytes) -> list[Bump]:
    """The packages the PR upgrades: direct dependencies of the root project, sorted by name.

    A direct dependency's installed version wins over its declared range. Top-level packages that changed only
    because something else was upgraded (transitive) count only when no direct dependency changed, as for a
    security bump of a transitive package; otherwise a transitive `argparse` would sort before the `js-yaml` the PR
    is about and become the package the agent is told to fix.
    """
    base, head = _packages(base_lock), _packages(head_lock)
    old_decl, new_decl = _declared(base), _declared(head)
    old_inst, new_inst = _installed(base), _installed(head)
    direct_names = set(old_decl) | set(new_decl)
    direct: dict[str, Bump] = {}
    for name in sorted(set(old_decl) & set(new_decl)):
        old, new = clean_range(old_decl[name]), clean_range(new_decl[name])
        if old != new and valid_name(name) and valid_version(old) and valid_version(new):
            direct[name] = Bump(name, old, new)
    transitive: dict[str, Bump] = {}
    for name in sorted(set(old_inst) & set(new_inst)):
        old, new = old_inst[name], new_inst[name]
        if old == new or not (valid_name(name) and valid_version(old) and valid_version(new)):
            continue
        (direct if name in direct_names else transitive)[name] = Bump(name, old, new)
    chosen = direct or transitive
    return [chosen[name] for name in sorted(chosen)]
