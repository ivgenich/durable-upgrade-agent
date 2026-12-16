"""Per-runner rules for the words after the runner's name: which shapes we accept, and how vitest is normalised.

Each function takes the words after the runner's name and returns the runner's argv (name included), or None.

Watch modes are refused: a run that waits for file changes never ends. One exception, on purpose: plain `vitest`
(no `run`, no `--run`). vitest picks run mode by itself when stdout is not a terminal or CI is set, and the
sandbox has no terminal, so `npm test` already ran it once there. We write that down as `vitest run ...`, so the
argv we run does not depend on how vitest detects a terminal. An explicit watch request (`vitest watch`,
`vitest dev`, `--watch`, `-w`) or another subcommand is refused.

node:test accepts `--require X` / `--import X` (also with `=` or `-r X`) before `--test`. After `--test` it
accepts paths and `--test-*` / `--experimental-test-*` flags only, so flags like `--eval` or `--watch` are refused.
"""

JEST_WATCH = frozenset({"--watch", "--watchAll"})
VITEST_WATCH = frozenset({"--watch", "-w", "--ui", "--standalone"})
VITEST_SUBCOMMANDS = frozenset({"run", "watch", "dev", "related", "bench", "init", "list", "typecheck"})
MOCHA_WATCH = frozenset({"--watch", "-w"})
NODE_PRELOAD = frozenset({"--require", "-r", "--import"})
NODE_TEST_FLAG_PREFIXES = ("--test-", "--experimental-test-")


def _flag_name(arg: str) -> str:
    return arg.split("=", 1)[0] if arg.startswith("--") else arg


def _has(args: tuple[str, ...], names: frozenset[str]) -> bool:
    return any(_flag_name(a) in names for a in args)


def jest(args: tuple[str, ...]) -> tuple[str, ...] | None:
    return None if _has(args, JEST_WATCH) else ("jest", *args)


def mocha(args: tuple[str, ...]) -> tuple[str, ...] | None:
    return None if _has(args, MOCHA_WATCH) else ("mocha", *args)


def vitest(args: tuple[str, ...]) -> tuple[str, ...] | None:
    if _has(args, VITEST_WATCH):
        return None
    if args[:1] == ("run",) or "--run" in args:
        return ("vitest", *args)
    if any(a in VITEST_SUBCOMMANDS for a in args):
        return None  # a subcommand we do not run, or `run` in a place where it may be a flag's value
    return ("vitest", "run", *args)


def node_test(args: tuple[str, ...]) -> tuple[str, ...] | None:
    i = 0
    while i < len(args) and args[i] != "--test":
        arg = args[i]
        if arg in NODE_PRELOAD and i + 1 < len(args) and not args[i + 1].startswith("-"):
            i += 2
        elif _flag_name(arg) in {"--require", "--import"} and "=" in arg and arg.split("=", 1)[1]:
            i += 1
        else:
            return None
    if i == len(args):
        return None
    for arg in args[i + 1 :]:
        if arg.startswith("-") and not arg.startswith(NODE_TEST_FLAG_PREFIXES):
            return None
    return ("node", *args)
