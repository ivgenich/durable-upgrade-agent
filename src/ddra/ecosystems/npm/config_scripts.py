"""The files a package.json script names on its command line, and the folders it runs in.

    configs()  `--config x`, `-c x`: a runner config
    loads()    `mocha -r x`, `jest --setupFiles x y`, `node --import x`, NODE_OPTIONS="--require x": a file that runs
               before or around the tests. test/mocha.opts holds the same flags
    roots()    `--rootDir x`, `--root x`: the folder a config's values are relative to
    moves()    `cd x && ...`, `--prefix x`: the folder a command runs in

A script is read as text. A file that a script runs itself (`node scripts/test.js`) is not read. Linear in the text.
"""

import re
from collections.abc import Iterator

# mocha's `-c` takes no value: the next word is then only a file that looks like a reference, which costs the agent a
# write, never a check.
_CONFIG_FLAG = re.compile(r"""(?:^|[\s;&|(])(?:--config|-c)(?:=|\s+)(?:"([^"]+)"|'([^']+)'|([^\s"';&|()]+))""")
_ROOT_FLAG = re.compile(r"""\s--(?:rootDir|root)(?:=|\s+)["']?([^\s"';&|()]+)""")
_VITEST_ROOT = re.compile(r"""\bvitest\b[^;&|]{0,300}?\s-r(?:=|\s+)["']?([^\s"';&|()]+)""")
_MOVE = re.compile(r"""(?:\bcd|\s--(?:prefix|cwd|dir)|\s-C)(?:=|\s+)["']?([^\s"';&|()]+)""")
_WORD = re.compile(r""""([^"]*)"|'([^']*)'|([^\s"';&|()]+)|([;&|()])""")
_ONE = frozenset(
    {
        *("-r", "--require", "--file", "--import", "--loader", "--experimental-loader", "--opts"),
        *("--globalsetup", "--globalteardown", "--testenvironment", "--env", "--environment", "--resolver"),
        *("--runner", "--testrunner", "--testsequencer", "--testresultsprocessor", "--preset", "--reporter"),
    }
)
_MANY = frozenset({"--setupfiles", "--setupfilesafterenv", "--reporters", "--snapshotserializers"})
_MAX_DEPTH = 3  # quoted commands inside quoted commands


def configs(script: str) -> list[str]:
    return [next(g for g in m.groups() if g is not None) for m in _CONFIG_FLAG.finditer(script)]


def roots(script: str) -> list[str]:
    return [m.group(1) for pattern in (_ROOT_FLAG, _VITEST_ROOT) for m in pattern.finditer(script)]


def moves(script: str) -> list[str]:
    return [m.group(1) for m in _MOVE.finditer(script)]


def _flag(word: str) -> str:
    """jest takes `--setupFilesAfterEnv` and `--setup-files-after-env`: one spelling for both."""
    return "--" + word[2:].replace("-", "").lower() if word.startswith("--") else word


_ONE_SPELLING = frozenset(_flag(f) for f in _ONE)


def loads(script: str) -> list[str]:
    """The values of the flags that name a file to run, in order."""
    return list(dict.fromkeys(_loads(script, 0)))


def _loads(script: str, depth: int) -> Iterator[str]:
    wanted = ""  # the flag whose value comes next: one word, or every word up to the next flag
    for match in _WORD.finditer(script):
        double, single, bare, end = match.groups()
        quoted = double if double is not None else single
        if quoted is not None and depth < _MAX_DEPTH and re.search(r"\s|^-", quoted):
            yield from _loads(quoted, depth + 1)  # NODE_OPTIONS="--import ./x.js", bash -c "jest ..."
        if end is not None:
            wanted = ""
            continue
        word = quoted if quoted is not None else bare
        if quoted is None and (at := word.find("=-")) > 0 and depth < _MAX_DEPTH:
            word = word[at + 1 :]  # NODE_OPTIONS=--import=./x.js
        if quoted is None and word.startswith("-"):
            name, equals, value = word.partition("=")
            flag = _flag(name)
            wanted = flag if flag in _ONE_SPELLING or flag in _MANY else ""
            if not (wanted and equals and value):
                continue  # `--flag=` before a quoted value, or `--flag value`: the value is the next word
            word = value
        if wanted:
            yield from (part for part in word.split(",") if part)
            wanted = wanted if wanted in _MANY else ""
