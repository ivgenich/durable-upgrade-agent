"""Check a runner's arguments against an allowlist of flags. Any flag not on the list makes the script refused.

Spellings: yargs (jest, mocha) reads `--watch-all` as `--watchAll`, and node reads `_` as `-`. So a long flag's
name is compared after lower-casing and dropping `-` and `_`. That can only let through an odd spelling of an
allowed flag, never a flag that is not on the list. Grouped short flags (`-bw`) are split, as yargs and mri do, and
each letter must be allowed; a letter that takes a value must come last in its group. A flag that takes a value
reads it after `=` or from the next word, and the value must pass that flag's own check. A boolean flag with `=`
(`--ci=false`) is refused. Words that are not flags must pass the runner's `positional` check.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

from ddra.core import path_policy

type Check = Callable[[str], bool]
_PATH = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_./@+-]*")


@dataclass(frozen=True, slots=True)
class FlagSpec:
    """Allowed flags. Each maps to None (an on/off flag) or to the check its value must pass."""

    long: Mapping[str, Check | None]
    short: Mapping[str, Check | None]
    positional: Check


def norm(name: str) -> str:
    return name.lower().replace("-", "").replace("_", "")


def allowed(args: tuple[str, ...], spec: FlagSpec) -> bool:
    """True when every word of `args` is an allowed flag, its value, or an allowed positional word."""
    i = 0
    while i < len(args):
        arg = args[i]
        if arg.startswith("--"):
            name, eq, value = arg[2:].partition("=")
            if not name or norm(name) not in spec.long:
                return False
            check = spec.long[norm(name)]
            if check is None:
                if eq:
                    return False
            elif not eq:
                i += 1
                if i == len(args) or args[i].startswith("-") or not check(args[i]):
                    return False
            elif not check(value):
                return False
        elif arg.startswith("-") and len(arg) > 1:
            letters = arg[1:]
            for j, letter in enumerate(letters):
                if letter not in spec.short:
                    return False
                check = spec.short[letter]
                if check is not None:
                    i += 1
                    if j != len(letters) - 1 or i == len(args) or args[i].startswith("-") or not check(args[i]):
                        return False
        elif not arg or arg == "-" or not spec.positional(arg):
            return False
        i += 1
    return True


def choice(*values: str) -> Check:
    options = frozenset(values)
    return lambda value: value in options


def number(value: str) -> bool:
    return value.isdigit() and len(value) <= 9


def anything(value: str) -> bool:
    return bool(value) and not value.startswith("-")


def config_path(value: str) -> bool:
    """A config file the agent cannot write (path_policy refuses it): never inline JSON, never outside the repo."""
    if not _PATH.fullmatch(value):
        return False
    parts = [p for p in PurePosixPath(value).parts if p != "."]
    if not parts or ".." in parts:
        return False
    return path_policy.write_refusal("/".join(parts)) is not None
