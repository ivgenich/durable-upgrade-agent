"""Reading committed result files: every failure names the file, so a broken result stops the build loudly."""

import json
from pathlib import Path


class SiteSourceError(ValueError):
    """A result file is missing, does not parse, or lacks a field the page needs."""


def read_text(root: Path, rel: str) -> str:
    """A regular file inside `root`. A symbolic link is refused, and so is a path that leads outside `root`."""
    path = root / rel
    if path.is_symlink():
        raise SiteSourceError(f"{rel}: a symbolic link, not read")
    if not path.resolve().is_relative_to(root.resolve()):
        raise SiteSourceError(f"{rel}: outside {root}, not read")
    if not path.is_file():
        raise SiteSourceError(f"{rel}: file not found")
    return path.read_text(encoding="utf-8")


def read_json(root: Path, rel: str) -> object:
    try:
        return json.loads(read_text(root, rel))
    except json.JSONDecodeError as exc:
        raise SiteSourceError(f"{rel}: not valid JSON ({exc})") from exc


def read_object(root: Path, rel: str) -> dict[str, object]:
    value = read_json(root, rel)
    if not isinstance(value, dict):
        raise SiteSourceError(f"{rel}: expected a JSON object")
    return value


def need_int(data: dict[str, object], key: str, rel: str) -> int:
    value = data.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise SiteSourceError(f"{rel}: field {key!r} must be an integer, got {value!r}")
    return value


def need_str(data: dict[str, object], key: str, rel: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise SiteSourceError(f"{rel}: field {key!r} must be a non-empty string, got {value!r}")
    return value


def rel_glob(root: Path, pattern: str) -> list[str]:
    """Repo-relative POSIX paths matching `pattern`, sorted."""
    return sorted(p.relative_to(root).as_posix() for p in root.glob(pattern) if p.is_file())
