"""Reading a pip requirements file as data: logical lines, pins, hashes and option lines. Never runs anything.

pip joins a line ending in `\\` with the next one (never a comment line), then drops a `#` comment that starts the
line or follows whitespace. What is left is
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
# PEP 440 (the public spec's regex, as packaging has it), case-insensitive: anything else after `==` is not a
# registry version. pip reads `six==1.16.0.zip` as a local archive path, not a pin.
_PEP440 = re.compile(
    r"^v?(?:(?:[0-9]+!)?[0-9]+(?:\.[0-9]+)*(?:[-_.]?(?:a|b|c|rc|alpha|beta|pre|preview)[-_.]?[0-9]*)?"
    r"(?:-[0-9]+|[-_.]?(?:post|rev|r)[-_.]?[0-9]*)?(?:[-_.]?dev[-_.]?[0-9]*)?)(?:\+[a-z0-9]+(?:[-_.][a-z0-9]+)*)?$",
    re.IGNORECASE,
)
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


_BOMS = (b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")  # UTF-8, UTF-16 LE/BE (the UTF-32 BOMs start with these)
_CODING = re.compile(rb"coding[:=]")  # pip: ENCODING_RE = coding[:=]\s*([-\w.]+), on a `#` line


def decode(data: bytes) -> str | None:
    """The text pip reads, or None when pip might read other text than UTF-8 gives. pip honours a BOM, then a
    PEP 263 `coding:` declaration in the first two lines, before it tries UTF-8 (`req_file._decode_req_file`;
    `utils.encoding.auto_decode` in pip 24), so a `# coding: utf-7` line lets a file hide lines from a UTF-8
    reader. Any BOM, any `coding:` or `coding=` in the first two lines (with or without `#`), and bytes that are
    not UTF-8 are refused; everything else decodes the same way for pip and for us."""
    if data.startswith(_BOMS) or any(_CODING.search(line) for line in data.split(b"\n")[:2]):
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def is_name(text: str) -> bool:
    """A distribution name as PyPI accepts it: ASCII letters, digits and inner `.`, `_`, `-`; nothing else."""
    return re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?", text) is not None


def is_version(text: str) -> bool:
    """A PEP 440 version and nothing around it."""
    return text.isascii() and _PEP440.fullmatch(text) is not None


def comment_at(line: str) -> int:
    """Where pip's COMMENT_RE `(^|\\s+)#.*$` would start its match in `line`, or -1: the whitespace run before the
    first `#` that starts the line or follows whitespace. A linear scan (the regex backtracks quadratically on
    long runs of whitespace)."""
    run = 0
    for i, ch in enumerate(line):
        if ch == "#" and (i == 0 or line[i - 1].isspace()):
            return run if i > 0 else 0
        if not ch.isspace():
            run = i + 1
    return -1


def logical_lines(text: str) -> list[str]:
    """Lines as pip 25.0.1 / 26.3 read them (`pip._internal.req.req_file.preprocess`): first continuations are
    joined (a line ending in `\\` is joined with the next, except a line that is a comment: a comment never
    continues), then comments are stripped and blank lines dropped. Ported line by line, because the order matters:
    stripping comments first would let `# note \\` hide the next line from the audit while pip still reads it.
    `tests/sandbox/test_requirements_parser_vs_pip.py` compares this with pip itself in both images.
    (pip then expands `${VAR}`; a line that uses one is never a valid pin here, so it is refused.)"""
    joined: list[str] = []
    pending: list[str] = []
    for line in text.splitlines():
        is_comment = comment_at(line) == 0
        if not line.endswith("\\") or is_comment:
            if is_comment:
                line = " " + line
            if pending:
                pending.append(line)
                joined.append("".join(pending))
                pending = []
            else:
                joined.append(line)
        else:
            pending.append(line.strip("\\"))
    if pending:
        joined.append("".join(pending))
    out = []
    for line in joined:
        at = comment_at(line)
        line = (line[:at] if at >= 0 else line).strip()
        if line:
            out.append(line)
    return out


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
    if pin and not _PEP440.match(pin[2]):
        return Requirement(line, normalize(m[1]), None, hashes, direct=True)  # e.g. `six==1.16.0.zip`: a path
    return Requirement(line, normalize(m[1]), pin[2] if pin else None, hashes, direct=False)


def parse(text: str) -> list[Requirement | OptionLine]:
    return [parse_line(line) for line in logical_lines(text)]


def requirements(text: str) -> list[Requirement]:
    return [r for r in parse(text) if isinstance(r, Requirement)]


def pins(text: str) -> dict[str, str]:
    """name -> pinned version, for the pinned requirements of a file."""
    return {r.name: r.version for r in requirements(text) if r.version is not None}
