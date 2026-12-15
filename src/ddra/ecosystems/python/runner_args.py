"""The arguments `.github/ddra.toml` may pass to `python -m pytest` and `python -m unittest`: an allow-list.

A runner option can load code or change what counts as a test: `-p mod` and `-o addopts=-pmod` load a repository
module as a pytest plugin (the agent may rewrite it), `-c` / `--rootdir` / `--confcutdir` pick another config,
`--pyargs` and `--import-mode` change imports, `-W error::pkg.Warning` imports a module. So only options that pick
output, stop early or select tests by name are allowed, and every other argument must be a plain relative path in
normal form (pytest: a file or folder, optionally with `::test` ids; unittest: a dotted test name with a `test*`
part). Anything else is refused (repo_config_invalid).

pytest (8.x): -q -qq -v -vv -x -s -l --strict-markers --strict-config --no-header --disable-warnings, -r<chars>,
  --tb=<auto|long|short|line|native|no>, --maxfail=<n>, --durations=<n>, -k <expr>, -m <expr>.
unittest: discover [-s <dir>] [-t <dir>] [-p <pattern>], -v -q -f -b -c --locals, -k <pattern>, --durations <n>.
"""

import posixpath
import re

PYTEST_FLAGS = frozenset({"-q", "-qq", "-v", "-vv", "-x", "-s", "-l", "--strict-markers", "--strict-config",
                          "--no-header", "--disable-warnings"})  # fmt: skip
# A value may not start with `-`: pytest would read `-k -p` as another option, not an expression.
PYTEST_VALUED = {"-k": re.compile(r"^(?!-)[^\n]{1,200}$"), "-m": re.compile(r"^(?!-)[^\n]{1,200}$")}
PYTEST_EQUALS = {
    "--tb": re.compile(r"^(auto|long|short|line|native|no)$"),
    "--maxfail": re.compile(r"^[0-9]{1,4}$"),
    "--durations": re.compile(r"^[0-9]{1,4}$"),
}
_REPORT_CHARS = re.compile(r"^-r[fEsxXpPaAN]{1,10}$")
UNITTEST_FLAGS = frozenset({"-v", "-q", "-f", "-b", "-c", "--locals"})
UNITTEST_VALUED = {
    "-k": re.compile(r"^(?!-)[^\n]{1,200}$"),
    "--durations": re.compile(r"^[0-9]{1,4}$"),
}
DISCOVER_DIRS = frozenset({"-s", "-t"})
_PATTERN = re.compile(r"^[A-Za-z0-9_*?.\[\]-]{1,100}$")
_PATH = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,200}$")
_DOTTED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*){0,20}$")
_NODE_ID = re.compile(r"^[A-Za-z0-9_\[\]-]{1,200}$")


def normal_path(path: str) -> bool:
    """A relative path in normal form: no `..`, `.`, `//`, leading `/` or trailing `/`; equal to its normpath.
    The repository root itself is `.`."""
    if path == ".":
        return True
    if not _PATH.fullmatch(path) or path.startswith("/") or posixpath.normpath(path) != path:
        return False
    return ".." not in path.split("/")


def pytest_problem(args: list[str]) -> str | None:
    """Why these pytest arguments are refused, or None."""
    i = 0
    while i < len(args):
        a = args[i]
        if a in PYTEST_FLAGS or _REPORT_CHARS.fullmatch(a):
            i += 1
            continue
        if a in PYTEST_VALUED:
            if i + 1 >= len(args) or not PYTEST_VALUED[a].fullmatch(args[i + 1]):
                return f"{a} needs a value"
            i += 2
            continue
        name, eq, value = a.partition("=")
        if eq and name in PYTEST_EQUALS:
            if not PYTEST_EQUALS[name].fullmatch(value):
                return f"{a}: not an allowed value"
            i += 1
            continue
        if a.startswith("-"):
            return f"{a}: not an allowed pytest option (see ecosystems/python/runner_args.py)"
        path, _, node = a.partition("::")
        if not normal_path(path) or (node and not all(_NODE_ID.fullmatch(p) for p in node.split("::"))):
            return f"{a}: a test path must be relative and in normal form"
        i += 1
    return None


def unittest_problem(args: list[str]) -> str | None:
    """Why these unittest arguments are refused, or None."""
    discover = bool(args) and args[0] == "discover"
    rest = args[1:] if discover else args
    i = 0
    while i < len(rest):
        a = rest[i]
        if a in UNITTEST_FLAGS:
            i += 1
            continue
        if a in UNITTEST_VALUED or (discover and a in (*DISCOVER_DIRS, "-p")):
            value = rest[i + 1] if i + 1 < len(rest) else ""
            ok = (
                normal_path(value)
                if a in DISCOVER_DIRS
                else _PATTERN.fullmatch(value)
                if a == "-p"
                else UNITTEST_VALUED[a].fullmatch(value)
            )
            if not ok:
                return f"{a} {value!r}: not an allowed value"
            i += 2
            continue
        if a.startswith("-"):
            return f"{a}: not an allowed unittest option (see ecosystems/python/runner_args.py)"
        if discover:
            return f"{a}: give discover its folders with -s / -t"
        if not _DOTTED.fullmatch(a) or not any(part.startswith("test") for part in a.split(".")):
            return f"{a}: a test name must be dotted and name a test* module, class or method"
        i += 1
    return None
