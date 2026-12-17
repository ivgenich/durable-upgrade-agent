"""Lockfile hosts the sandbox cannot reach: read before the install, so such a case ends early at $0.

The sandbox install goes through the egress proxy, which tunnels only `CONNECT <host>:443` to the hosts in
proxy_program.ALLOWED_HOSTS. A lockfile that resolves a package anywhere else cannot install there.

What is read (pure, no network):
- package-lock.json / npm-shrinkwrap.json: every `resolved` under `packages` (lockfile v2 and v3) and under
  `dependencies`, nested (v1).
- yarn.lock v1: every `resolved` line.
Yarn Berry lockfiles are not read: the build refuses them before this check (security.lockfile_kind).

How a `resolved` value is judged:
- https:// on an allowed host, port 443 or none: fine.
- http://, or https:// on any other host or port: blocked; reported as its host (with the scheme when not https).
- git (git:, git+ssh:, git+https:, github: and the like) and any other URL scheme: blocked; the proxy carries
  no git.
- file: and link: specs, and a value with no scheme (npm writes a workspace or `link` entry as a relative path):
  local, no network, so fine.
An entry with no `resolved` is fetched from the configured registry: fine.
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ddra.bench.real.build import OutOfScopeError
from ddra.sandbox.egress.proxy_program import ALLOWED_HOSTS
from ddra.security.lockfile_kind import NPM_LOCKS, YARN_LOCK

LOCAL_SCHEMES = frozenset({"file", "link"})
_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):")
_YARN_RESOLVED = re.compile(r'^\s+resolved\s+"?([^"\s]+)"?\s*$')
MAX_SHOWN = 4


class BlockedHostError(OutOfScopeError):
    """The lockfile resolves a package from a host the sandbox proxy blocks. `hosts` lists them, sorted."""

    def __init__(self, hosts: list[str]) -> None:
        self.hosts = hosts
        super().__init__(f"lockfile resolves packages from {', '.join(hosts[:MAX_SHOWN])}")


def blocked(resolved: str, allowed: frozenset[str] = frozenset(ALLOWED_HOSTS)) -> str | None:
    """The blocked host a `resolved` value needs, or None when it is local or allowed (module docstring)."""
    m = _SCHEME.match(resolved)
    if m is None:
        return None
    scheme = m[1].casefold()
    if scheme in LOCAL_SCHEMES:
        return None
    try:
        parts = urlsplit(resolved)
        host, port = (parts.hostname or "").casefold(), parts.port
    except ValueError:
        return f"{scheme}:(unreadable)"
    if scheme == "https" and host in allowed and port in (None, 443):
        return None
    where = parts.netloc.rsplit("@", 1)[-1].casefold()  # without any user name
    if scheme == "https":
        return where
    return f"{scheme}://{where}" if where else f"{scheme}:"  # e.g. "git+ssh://github.com", "github:"


def _npm_resolved(lock: Any) -> Iterator[str]:
    if not isinstance(lock, dict):
        return
    for entry in (lock.get("packages") or {}).values() if isinstance(lock.get("packages"), dict) else ():
        if isinstance(entry, dict) and isinstance(entry.get("resolved"), str):
            yield entry["resolved"]
    stack = [lock.get("dependencies")]
    while stack:
        deps = stack.pop()
        if not isinstance(deps, dict):
            continue
        for entry in deps.values():
            if isinstance(entry, dict):
                if isinstance(entry.get("resolved"), str):
                    yield entry["resolved"]
                stack.append(entry.get("dependencies"))


def _yarn_resolved(text: str) -> Iterator[str]:
    for line in text.splitlines():
        if m := _YARN_RESOLVED.match(line):
            yield m[1]


def resolved_values(repo: Path, ecosystem: str) -> list[str]:
    """Every `resolved` value in the project's lockfile of `ecosystem` (npm or yarn); [] when there is none."""
    if ecosystem == "yarn":
        path = repo / YARN_LOCK
        if path.is_symlink() or not path.is_file():
            return []
        return list(_yarn_resolved(path.read_text(encoding="utf-8", errors="replace")))
    out: list[str] = []
    for name in NPM_LOCKS:
        path = repo / name
        if path.is_symlink() or not path.is_file():
            continue
        try:
            out += _npm_resolved(json.loads(path.read_text(encoding="utf-8", errors="replace")))
        except json.JSONDecodeError:
            continue  # an unreadable lockfile fails at install, as before
    return out


def blocked_hosts(repo: Path, ecosystem: str) -> list[str]:
    """The hosts (sorted, without repeats) the lockfile needs that the sandbox proxy blocks."""
    return sorted({h for value in resolved_values(repo, ecosystem) if (h := blocked(value)) is not None})


def check(repo: Path, ecosystem: str) -> None:
    """Raise BlockedHostError when the lockfile needs a host the sandbox proxy blocks."""
    if hosts := blocked_hosts(repo, ecosystem):
        raise BlockedHostError(hosts)
