"""Reading a pip requirements file as data: logical lines, pins, hashes and option lines. Never runs anything.

pip joins a line ending in `\\` with the next one and drops a `#` comment that follows whitespace. What is left is
either an option line (`-r other.txt`, `--index-url ...`, `-e path`) or a requirement (`name[extra]==1.0; marker
--hash=sha256:...`). Only what the gates and the layout check need is parsed: the name, whether it is pinned with
`==`/`===`, its version, its hashes, and whether it points anywhere but the registry (a URL, a path, `-e`).
All patterns are linear (no nested quantifiers).
"""

import re
from dataclasses import dataclass

_NAME = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*")
_PIN = re.compile(r"^(===?)\s*([A-Za-z0-9][A-Za-z0-9.+!_-]*)\s*$")
_HASH = re.compile(r"--hash[=\s]+(sha256|sha384|sha512):([0-9a-fA-F]+)")
_COMMENT = re.compile(r"(?:^|\s)#.*$")
# Options that only change how pip reads the other lines; every other option is treated as a source option.
INCLUDE_OPTIONS = ("-r", "--requirement", "-c", "--constraint")
# Options that fetch from somewhere other than the default index, or install a path: a human must look.
SOURCE_OPTIONS = (
    "-e",
    "--editable",
    "-i",
    "--index-url",
    "--extra-index-url",
    "-f",
    "--find-links",
    "--trusted-host",
    "--no-index",
)


@dataclass(frozen=True)
class Requirement:
    line: str  # the logical line, comments removed
    name: str  # normalised (PEP 503): lower case, runs of -_. as one -
    version: str | None  # the pinned version, or None when not pinned with == / ===
    hashes: tuple[str, ...]
    direct: bool  # a URL or path (`name @ https://...`, `./pkg`, `git+...`): not the registry


@dataclass(frozen=True)
class OptionLine:
    line: str
    option: str  # e.g. "-r", "--index-url"
    value: str


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def logical_lines(text: str) -> list[str]:
    """Lines as pip reads them: continuations joined, comments and blank lines dropped."""
    out: list[str] = []
    pending = ""
    for raw in text.splitlines():
        if raw.endswith("\\"):
            pending += raw[:-1] + " "
            continue
        line = _COMMENT.sub("", pending + raw).strip()
        pending = ""
        if line:
            out.append(line)
    if pending.strip():
        out.append(_COMMENT.sub("", pending).strip())
    return [line for line in out if line]


def parse_line(line: str) -> Requirement | OptionLine:
    if line.startswith("-"):
        head, _, tail = line.partition(" ")
        if head.startswith("--"):
            option, _, glued = head.partition("=")  # --index-url=https://... or --index-url https://...
        else:
            option, glued = head[:2], head[2:]  # -rother.txt or -r other.txt
        return OptionLine(line, option, f"{glued} {tail}".strip())
    hashes = tuple(f"{m[1].lower()}:{m[2].lower()}" for m in _HASH.finditer(line))
    spec = _HASH.sub("", line).strip()
    spec = spec.split(";", 1)[0].strip()  # an environment marker does not change what is installed
    m = _NAME.match(spec)
    if m is None or "://" in spec or spec.startswith((".", "/")):
        return Requirement(line, normalize(spec.split()[0]) if spec else "", None, hashes, direct=True)
    rest = spec[m.end() :]
    if rest.startswith("@"):
        return Requirement(line, normalize(m[1]), None, hashes, direct=True)
    pin = _PIN.match(rest)
    return Requirement(line, normalize(m[1]), pin[2] if pin else None, hashes, direct=False)


def parse(text: str) -> list[Requirement | OptionLine]:
    return [parse_line(line) for line in logical_lines(text)]


def requirements(text: str) -> list[Requirement]:
    return [r for r in parse(text) if isinstance(r, Requirement)]


def pins(text: str) -> dict[str, str]:
    """name -> pinned version, for the pinned requirements of a file."""
    return {r.name: r.version for r in requirements(text) if r.version is not None}
