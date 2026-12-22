"""The project's own name and version, for `importlib.metadata`, from pyproject.toml alone. Pure: nothing runs.

The project is never installed, because that runs its build backend. So `importlib.metadata.version("<itself>")` used
to raise in every check, although the tests do import the project from the work tree. After the install, WRITE_SCRIPT
puts one folder with only METADATA and INSTALLER in the environment (sandbox.python_metadata runs it).

  who gets one     a project its own tools would install: uv.lock has the root as `editable = "."`; for pip,
                   pyproject.toml has a [build-system] table. Any other project gets nothing, as before.
  name             a static `[project]` name in the form PyPI accepts
  version          the static one, in its normal form. A dynamic version is worked out by the build backend (from git
                   tags, or by running repo code), so we cannot know it: it is UNKNOWN_VERSION, which says so.
                   A static version that is not PEP 440 gives nothing.
  entry points     never written, whatever the group. pytest loads `pytest11` by itself, other installed tools
                   load their own groups, and each entry names repository code to import. Code that looks up its own
                   entry points finds none, as before.
  dependencies     not written: `requires()` is None, so nothing checks them against what is installed
"""

import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ddra.ecosystems.python import requirements as reqs
from ddra.ecosystems.python.layout import PYPROJECT, UV_LOCK, Layout

# Three numbers, so code that reads the version as semver or as major.minor.patch can parse it; the label says who
# wrote it (versioneer reports "0+unknown" when it finds no version).
UNKNOWN_VERSION = "0.0.0+ddra.unknown"
INSTALLER = "ddra-metadata-only"
WRITE_FAILED_MARK = "ddra: metadata_write_failed"  # in an install's output: the packages installed, this write failed
MAX_PYPROJECT_BYTES = 1_000_000
MAX_NAME = 100
MAX_VERSION = 100


@dataclass(frozen=True)
class Declared:
    name: str
    version: str


def _toml(data: bytes | None) -> dict[str, Any]:
    try:
        return tomllib.loads(data.decode("utf-8")) if data else {}
    except tomllib.TOMLDecodeError, UnicodeDecodeError, RecursionError:
        return {}


def _editable_root(lock: dict[str, Any], name: str) -> bool:
    packages = lock.get("package")
    return any(
        isinstance(p, dict) and p.get("source") == {"editable": "."} and reqs.normalize(str(p.get("name"))) == name
        for p in (packages if isinstance(packages, list) else [])
    )


def declared(layout: Layout, read: Callable[[str], bytes | None]) -> Declared | None:
    """What to write for this project, or None. `read(path)`: a file of the tree without the agent's edits, None for
    a symlink (CanonicalTree.base_bytes)."""
    data = read(PYPROJECT)
    if data is None or len(data) > MAX_PYPROJECT_BYTES:
        return None
    doc = _toml(data)
    project = doc.get("project")
    name = project.get("name") if isinstance(project, dict) else None
    if not isinstance(project, dict) or not isinstance(name, str) or len(name) > MAX_NAME or not reqs.is_name(name):
        return None
    if layout.kind == "uv":
        installs = _editable_root(_toml(read(UV_LOCK)), reqs.normalize(name))
    else:
        installs = isinstance(doc.get("build-system"), dict)
    if not installs:
        return None
    version, dynamic = project.get("version"), project.get("dynamic")
    if version is None and isinstance(dynamic, list) and "version" in dynamic:
        return Declared(name, UNKNOWN_VERSION)
    if not isinstance(version, str) or len(version) > MAX_VERSION or not reqs.is_version(version):
        return None
    return Declared(name, version)


# Runs in a container of its own after the install (stdlib and the image's pip, `python3 -I`, no network). argv: the
# venv; DDRA_METADATA: JSON [name, version]. It never replaces anything: a distribution of that name that is already
# there wins, and the folder and both files must be new. A package whose metadata cannot be read counts by its folder
# name alone: it must not fail an install that worked. The site-packages folder is the running interpreter's, because a
# wheel can add a second lib/python3.x.
WRITE_SCRIPT = r"""
import json, os, re, sys
from importlib.metadata import distributions
from pip._vendor.packaging.version import Version
name, version = json.loads(os.environ["DDRA_METADATA"])
version = str(Version(version))
norm = lambda s: re.sub(r"[-_.]+", "-", s).lower()
site = "%s/lib/python%d.%d/site-packages" % (sys.argv[1], *sys.version_info[:2])
taken = {norm(e.rsplit(".", 1)[0].split("-")[0]) for e in os.listdir(site) if e.endswith((".dist-info", ".egg-info"))}
for d in distributions(path=[site]):
    try:
        taken.add(norm(d.metadata.get("Name") or ""))
    except Exception:
        pass
if norm(name) in taken:
    sys.exit(0)
folder = os.path.join(site, "%s-%s.dist-info" % (norm(name).replace("-", "_"), version))
os.mkdir(folder)
for file, text in (("INSTALLER", "@INSTALLER@\n"),
                   ("METADATA", "Metadata-Version: 2.1\nName: %s\nVersion: %s\n" % (name, version))):
    with open(os.path.join(folder, file), "x", encoding="utf-8") as f:
        f.write(text)
""".replace("@INSTALLER@", INSTALLER)
