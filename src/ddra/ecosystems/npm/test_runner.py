"""Which test runner a repo's `scripts.test` starts, so ddra can run that runner itself with its own reporter.

Input: the base branch's package.json. For npm the test command is always `npm test` (dispatch.NPM_TEST_CMD;
.github/ddra.toml is read for Python repos only), so `scripts.test` is the whole story. The agent cannot change
the scripts (security.scripts_check) or the runner configs (security.path_policy).

The grammar is strict (docs: npm-outcomes-design.md, section 2):

    [NAME=val ...] [cross-env NAME=val ...] [nyc|c8 [--flag=val | --bool-flag ...]] RUNNER [args]
    RUNNER: jest | vitest [run] | mocha | node [--require X | --import X]* --test

Anything else returns None, and the repo keeps the "script runner" status. That includes chains (`&&`, `;`, `|`,
`run-s`, `run-p`), a package manager inside the script (`npm run`, `yarn`, `npx`), workspaces (`-w`,
`--workspace`), a `pretest` or `posttest` script (npm would run it too), any assignment to NODE_OPTIONS, and any
shell syntax that shell_words does not accept. Runner-specific rules (watch modes, node flags) are in
runner_args. The wrappers' flags must be `--name=value` or a known on/off flag, because a bare `--name value`
would leave us guessing which word is the command.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from ddra.ecosystems.npm import runner_args, shell_words

type Kind = Literal["jest", "vitest", "mocha", "node_test"]

_RUNNERS: dict[str, tuple[Kind, Callable[[tuple[str, ...]], tuple[str, ...] | None]]] = {
    "jest": ("jest", runner_args.jest),
    "vitest": ("vitest", runner_args.vitest),
    "mocha": ("mocha", runner_args.mocha),
    "node": ("node_test", runner_args.node_test),
}
WRAPPERS = frozenset({"nyc", "c8"})
WRAPPER_SWITCHES = frozenset({"--all", "--check-coverage", "--per-file", "--skip-full", "--skip-empty", "--clean",
                              "--no-clean", "--cache", "--no-cache", "--silent"})  # fmt: skip
# Package managers, script runners and workspace flags: refused anywhere in the script.
REFUSED_WORDS = frozenset({"npm", "yarn", "pnpm", "npx", "bun", "bunx", "corepack", "run-s", "run-p", "npm-run-all",
                           "npm-run-all2", "concurrently", "cross-env-shell", "-w", "--workspace",
                           "--workspaces"})  # fmt: skip
HOOK_SCRIPTS = ("pretest", "posttest")
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


@dataclass(frozen=True, slots=True)
class Runner:
    """The runner to start: its kind, the argv (wrapper included, env assignments removed) and the env to add."""

    kind: Kind
    argv: tuple[str, ...]
    env: tuple[tuple[str, str], ...] = ()


def detect(package_json: bytes) -> Runner | None:
    """The runner `npm test` starts for this package.json, or None when it is not one we can run directly."""
    try:
        data = json.loads(package_json)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return from_scripts(data.get("scripts"))


def from_scripts(scripts: object) -> Runner | None:
    """The runner for a package.json `scripts` object, or None."""
    if not isinstance(scripts, dict) or any(hook in scripts for hook in HOOK_SCRIPTS):
        return None
    test = scripts.get("test")
    return parse(test) if isinstance(test, str) else None


def parse(script: str) -> Runner | None:
    """The runner for one `scripts.test` string, or None. Does not look at pretest/posttest (from_scripts does)."""
    words = shell_words.split(script)
    if not words or any(w.text in REFUSED_WORDS or w.text.startswith("--workspace") for w in words):
        return None
    env: list[tuple[str, str]] = []
    i = 0
    while i < len(words) and _ASSIGNMENT.match(words[i].raw):  # sh assignments: the name must be unquoted
        env.append(_pair(words[i].text))
        i += 1
    if i < len(words) and words[i].text == "cross-env":
        i += 1
        while i < len(words) and _ASSIGNMENT.match(words[i].text):
            name, value = _pair(words[i].text)
            if "'" in value or '"' in value:
                return None  # cross-env strips its own quotes from values; refuse rather than copy that
            env.append((name, value))
            i += 1
    if any(name.upper() == "NODE_OPTIONS" for name, _ in env):
        return None
    rest = tuple(w.text for w in words[i:])
    wrapper, rest = _wrapper(rest)
    if wrapper is None or not rest or rest[0] not in _RUNNERS:
        return None
    kind, check = _RUNNERS[rest[0]]
    argv = check(rest[1:])
    return None if argv is None else Runner(kind, (*wrapper, *argv), tuple(env))


def _pair(word: str) -> tuple[str, str]:
    name, _, value = word.partition("=")
    return name, value


def _wrapper(words: tuple[str, ...]) -> tuple[tuple[str, ...] | None, tuple[str, ...]]:
    """(wrapper words, the rest); wrapper words are () without a wrapper and None when its flags are unclear."""
    if not words or words[0] not in WRAPPERS:
        return (), words
    i = 1
    while i < len(words) and words[i].startswith("-"):
        flag = words[i]
        if not (flag in WRAPPER_SWITCHES or (flag.startswith("--") and "=" in flag and len(flag.split("=")[0]) > 2)):
            return None, words
        i += 1
    return words[:i], words[i:]
