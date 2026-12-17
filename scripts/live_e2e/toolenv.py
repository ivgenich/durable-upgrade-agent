"""Allowlisted environments for the tools the matrix starts: gh, git, uv and the smee forwarder.

Each gets only the variables it needs to find itself and its own config. None gets the database URL, the
webhook secret or the Anthropic key, whatever the shell holds. The service's own environment is built apart
(env.service_env).
"""

import os
from collections.abc import Mapping

TOOL_KEYS = frozenset({"PATH", "HOME", "LANG", "TMPDIR", "GH_CONFIG_DIR"})
TOOL_PREFIXES = ("LC_", "XDG_")
GIT_KEYS = frozenset({"SSH_AUTH_SOCK"})  # a socket path, for a git remote over ssh; holds no secret itself
FORWARDER_KEYS = frozenset({"PATH", "HOME"})
FORWARDER_PREFIXES = ("npm_config_", "NPM_CONFIG_", "NODE_", "NVM_")


def _pick(source: Mapping[str, str], keys: frozenset[str], prefixes: tuple[str, ...]) -> dict[str, str]:
    return {k: v for k, v in source.items() if k in keys or k.startswith(prefixes)}


def tool_env(source: Mapping[str, str] | None = None, *, git: bool = False) -> dict[str, str]:
    """For gh, uv and git: PATH, HOME, LANG, LC_*, TMPDIR, XDG_*, GH_CONFIG_DIR (and SSH_AUTH_SOCK for git)."""
    keys = TOOL_KEYS | GIT_KEYS if git else TOOL_KEYS
    return _pick(os.environ if source is None else source, keys, TOOL_PREFIXES)


def gh_as(token: str, source: Mapping[str, str] | None = None) -> dict[str, str]:
    """For the one gh call made as the second account: the tool environment plus its token."""
    return {**tool_env(source), "GH_TOKEN": token}


def forwarder_env(source: Mapping[str, str] | None = None) -> dict[str, str]:
    """For the smee forwarder (npx): PATH, HOME and npm/node variables only."""
    return _pick(os.environ if source is None else source, FORWARDER_KEYS, FORWARDER_PREFIXES)
