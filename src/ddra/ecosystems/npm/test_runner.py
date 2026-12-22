"""Which test runner a repo's `scripts.test` starts, so ddra can run that runner itself with its own reporter.

Input: the base branch's package.json. For npm the test command is always `npm test` (dispatch.NPM_TEST_CMD;
.github/ddra.toml is read for Python repos only), so `scripts.test` is the whole story. The agent cannot change
the scripts (security.scripts_check) or the runner configs (core.path_policy).

The grammar is strict (docs: npm-outcomes-design.md, section 2):

    [NAME=val ...] [cross-env NAME=val ...] [nyc|c8 [--flag=val | --on-off-flag ...]] RUNNER [args]
    RUNNER: jest | vitest [run] | mocha | node --test

Anything else returns None, and the repo keeps the "script runner" status. A wrong None only costs coverage; a
wrong Runner would let a script run something we did not expect, so every part is an allowlist:
- env names: ENV_NAMES only. Names like PATH, NODE_OPTIONS, NODE_PATH, LD_PRELOAD or a runner's own settings
  change what runs or how, so they are refused, and so is any name we have not looked at;
- after `cross-env`, no quotes at all: cross-env expands `$VAR` and strips quotes itself, so the words it sees
  are not the words we parsed;
- wrapper and runner flags: the tables in runner_args;
- words: no package manager or script runner anywhere (`npm run`, `yarn`, `npx`, `run-s`, `run-p`), and no
  workspace flag (`-w`, `--workspace`);
- scripts: no `pretest` or `posttest` (npm would run it too);
- shell syntax: only what shell_words accepts (no `&&`, `;`, `|`, `$`, globs, redirections).

Whether a run with a Runner counts as checked also needs a base run with a passing test (outcomes.after_base).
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
# Env names a script may set: ones that pick colours, time zone or CI mode, and nothing that loads code.
ENV_NAMES = frozenset({"CI", "TZ", "NODE_ENV", "FORCE_COLOR", "NO_COLOR", "LANG", "LC_ALL"})
_ENV_VALUE = re.compile(r"[A-Za-z0-9_./:+-]*")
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

    @property
    def wrapped(self) -> bool:
        """Whether a coverage wrapper (nyc, c8) starts the runner: the guard cannot check such a run."""
        return bool(self.argv) and self.argv[0] in WRAPPERS


def detect(package_json: bytes) -> Runner | None:
    """The runner `npm test` starts for this package.json, or None when it is not one we can run directly."""
    try:
        data = json.loads(package_json)
    except ValueError, RecursionError:  # RecursionError: nested deeper than json reads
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
        if any("'" in w.raw or '"' in w.raw for w in words[i:]):
            return None
        i += 1
        while i < len(words) and _ASSIGNMENT.match(words[i].text):
            env.append(_pair(words[i].text))
            i += 1
    if not all(name in ENV_NAMES and _ENV_VALUE.fullmatch(value) for name, value in env):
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
        i += 1
    flags = words[1:i]
    return (words[:i], words[i:]) if runner_args.wrapper_flags(flags) else (None, words)
