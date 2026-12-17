"""Lockfile hosts the sandbox cannot reach: read before the install, so such a case ends early at $0.

The sandbox install goes through the egress proxy, which tunnels only `CONNECT <host>:443` to the hosts in
proxy_program.ALLOWED_HOSTS. A lockfile that resolves a package anywhere else cannot install there.

What is read (pure, no network):
- npm-shrinkwrap.json when there is one (npm reads it in place of package-lock.json), else package-lock.json:
  every `resolved` under `packages` (lockfile v2 and v3) and under `dependencies`, nested (v1).
- yarn.lock v1: every `resolved` line.
Yarn Berry lockfiles are not read: the build refuses them before this check (security.lockfile_kind).

A lockfile larger than MAX_LOCK_BYTES, or one too deep or too large to parse, ends the case (OutOfScopeError).

How a `resolved` value is judged:
- https:// on an allowed host, port 443 or none: fine.
- npm only: http:// or https:// on the host registry.npmjs.org, any port, is fine. npm's replace-registry-host
  setting (default "npmjs") makes npm fetch such a URL's path from the configured registry instead (npm 10:
  @npmcli/arborist 8 lib/arborist/reify.js #registryResolved compares the URL's hostname; the sandbox skips the
  repo's .npmrc, so that registry is https://registry.npmjs.org). Yarn v1 is kept strict: we have not checked
  that it rewrites registry.yarnpkg.com or registry.npmjs.org URLs the same way.
- http://, or https:// on any other host or port: blocked; reported as its host (with the scheme when not https).
  `https:host/x` and `https:/host/x` are read as `https://host/x`, as a WHATWG URL parser reads them; a URL with
  no host is reported as `https:(no host)`.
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
from ddra.security.lockfile_kind import PACKAGE_LOCK, SHRINKWRAP, YARN_LOCK

LOCAL_SCHEMES = frozenset({"file", "link"})
WEB_SCHEMES = frozenset({"http", "https"})
NPM_REWRITTEN_HOST = "registry.npmjs.org"  # npm's replace-registry-host default, "npmjs" (module docstring)
MAX_LOCK_BYTES = 64 * 1024 * 1024
_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):")
_YARN_RESOLVED = re.compile(r'^\s+resolved\s+"?([^"\s]+)"?\s*$')
MAX_SHOWN = 4


class BlockedHostError(OutOfScopeError):
    """The lockfile resolves a package from a host the sandbox proxy blocks. `hosts` lists them, sorted."""

    def __init__(self, hosts: list[str]) -> None:
        self.hosts = hosts
        super().__init__(f"lockfile resolves packages from {', '.join(hosts[:MAX_SHOWN])}")


def blocked(resolved: str, ecosystem: str = "npm", allowed: frozenset[str] = frozenset(ALLOWED_HOSTS)) -> str | None:
    """The blocked host a `resolved` value needs, or None when it is local or allowed (module docstring)."""
    m = _SCHEME.match(resolved)
    if m is None:
        return None
    scheme = m[1].casefold()
    if scheme in LOCAL_SCHEMES:
        return None
    if scheme in WEB_SCHEMES and not resolved[len(m[0]) :].startswith("//"):
        resolved = f"{scheme}://{resolved[len(m[0]) :].lstrip('/')}"  # https:host/x, https:/host/x (WHATWG)
    try:
        parts = urlsplit(resolved)
        host, port = (parts.hostname or "").casefold(), parts.port
    except ValueError:
        return f"{scheme}:(unreadable)"
    if scheme == "https" and host in allowed and port in (None, 443):
        return None
    if ecosystem == "npm" and scheme in WEB_SCHEMES and host == NPM_REWRITTEN_HOST:
        return None  # npm fetches this path from the configured registry (module docstring)
    where = parts.netloc.rsplit("@", 1)[-1].casefold()  # without any user name
    if scheme == "https":
        return where or "https:(no host)"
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


def _lockfile(repo: Path, ecosystem: str) -> Path | None:
    """The lockfile the install reads: yarn.lock, or npm-shrinkwrap.json before package-lock.json."""
    for name in (YARN_LOCK,) if ecosystem == "yarn" else (SHRINKWRAP, PACKAGE_LOCK):
        path = repo / name
        if not path.is_symlink() and path.is_file():
            return path
    return None


def resolved_values(repo: Path, ecosystem: str) -> list[str]:
    """Every `resolved` value in the project's lockfile of `ecosystem` (npm or yarn); [] when there is none. Raises
    OutOfScopeError when the lockfile is over MAX_LOCK_BYTES or too deep or large to parse (one case's ending)."""
    path = _lockfile(repo, ecosystem)
    if path is None:
        return []
    if (size := path.stat().st_size) > MAX_LOCK_BYTES:
        raise OutOfScopeError(f"{path.name} is {size} bytes, over {MAX_LOCK_BYTES}: not read")
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        if ecosystem == "yarn":
            return list(_yarn_resolved(text))
        return list(_npm_resolved(json.loads(text)))
    except json.JSONDecodeError:
        return []  # an unreadable lockfile fails at install, as before
    except (RecursionError, MemoryError) as exc:
        raise OutOfScopeError(f"{path.name} could not be parsed: {type(exc).__name__}") from exc


def blocked_hosts(repo: Path, ecosystem: str) -> list[str]:
    """The hosts (sorted, without repeats) the lockfile needs that the sandbox proxy blocks."""
    return sorted({h for value in resolved_values(repo, ecosystem) if (h := blocked(value, ecosystem)) is not None})


def check(repo: Path, ecosystem: str) -> None:
    """Raise BlockedHostError when the lockfile needs a host the sandbox proxy blocks."""
    if hosts := blocked_hosts(repo, ecosystem):
        raise BlockedHostError(hosts)
