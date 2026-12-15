"""What a patch stopped using from the bumped package, so the partial-migration check can ask the right question.

The rule (importers.check): a file that imports the bumped package and that the patch left alone needs a human look
only if it still uses something the patch removed from the importers it did fix:
- a name of the package's API that no longer appears anywhere in a fixed file: a member read on the package's
  binding (`fmt.oldFormat`, `fmt['oldFormat']`) or a name imported from it (`{ oldFn as f }`, `const { a } =
  require(...)`). Other identifiers (a local variable the fix dropped) are not evidence about other files;
- a way of importing the package that a fixed file no longer uses. The form includes the specifier (`fmt` moved to
  `fmt/legacy`) and a member read straight off `require(...)` (`require('fmt')` became `require('fmt').default`);
- a call of the package that a fixed file now awaits and no longer makes without `await` (the API became async).
An edit that only adds (a new option, one more call) or changes arguments in place gives no such evidence. Argument
order is not compared: telling a swap from two different calls needs the types, not the text.

Names are read on code with comments and strings removed (js_source.code_only), except the import forms and the
bracketed members, which need the string. Every scan is linear: a fixed number of regex passes per file, and the
import form is read from a bounded window before each specifier.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from ddra.security import js_source

_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
_KEYWORDS = frozenset(
    [
        "await",
        "break",
        "case",
        "catch",
        "class",
        "const",
        "continue",
        "debugger",
        "default",
        "delete",
        "do",
        "else",
        "enum",
        "export",
        "extends",
        "false",
        "finally",
        "for",
        "from",
        "function",
        "if",
        "implements",
        "import",
        "in",
        "instanceof",
        "interface",
        "let",
        "new",
        "null",
        "of",
        "package",
        "private",
        "protected",
        "public",
        "return",
        "static",
        "super",
        "switch",
        "this",
        "throw",
        "true",
        "try",
        "type",
        "typeof",
        "undefined",
        "var",
        "void",
        "while",
        "with",
        "yield",
        "as",
        "async",
        "get",
        "set",
        "readonly",
        "declare",
        "abstract",
        "any",
        "boolean",
        "number",
        "string",
        "unknown",
        "never",
        "object",
        "symbol",
        "bigint",
    ]
)
_SPECIFIER = re.compile(r"""(?:require\(\s*|import\(\s*|\bfrom\s+|^[ \t]*import\s+)(['"])([^'"\n]+)\1""", re.MULTILINE)
_WINDOW = 400  # characters before a specifier that may hold its import clause
_REQUIRE_TARGET = re.compile(r"\b(?:const|let|var)\s+(\{[^{}]*\}|[\w$]+)\s*=\s*(?:await\s+)?$")
_REQUIRE_MEMBER = re.compile(r"\s*\)\s*(?:\?\.|\.)\s*([A-Za-z_$][\w$]*)")  # `require('x').default`
_NAME = r"[A-Za-z_$][\w$]*"
_CALL = re.compile(rf"(?<![\w$.])({_NAME})(?:\s*(?:\?\.|\.)\s*({_NAME}))?\s*\(")
_AWAITED = re.compile(r"\bawait\s*$")
_BRACKET = re.compile(rf"""(?<![\w$.])({_NAME})\s*\[\s*(['"])({_NAME})\2\s*\]""")
Matches = Callable[[str], bool]  # does a specifier import the package (importers._imports for one package)


@dataclass(frozen=True)
class Removed:
    names: frozenset[str]  # API names a fixed importer no longer contains anywhere
    forms: frozenset[str]  # import forms (with specifier), or `unawaited <call>`, a fixed importer no longer uses

    def __bool__(self) -> bool:
        return bool(self.names or self.forms)


def identifiers(text: str) -> set[str]:
    """Every identifier in code, plus the names read with a quoted bracket (`x['name']`)."""
    return {m.group() for m in _IDENT.finditer(js_source.code_only(text))} - _KEYWORDS | {
        m.group(3) for m in _BRACKET.finditer(text)
    }


@dataclass(frozen=True)
class Bindings:
    objects: frozenset[str]  # local names bound to the package itself (default, namespace, `const x = require()`)
    named: dict[str, str]  # local name -> the name the package exports (named imports, destructured require)


def _named(clause: str, *, require: bool) -> dict[str, str]:
    """`{ a, b as c }` (import) or `{ a, b: c }` (require) -> {local: exported}."""
    out: dict[str, str] = {}
    inner = clause[clause.find("{") + 1 : clause.rfind("}")] if "{" in clause else ""
    for part in inner.split(","):
        bits = part.replace("type ", "").split(":" if require else " as ")
        exported, local = bits[0].strip(), bits[-1].strip().split("=")[0].strip()
        if re.fullmatch(_NAME, exported) and re.fullmatch(_NAME, local):
            out[local] = exported
    return out


def bindings(text: str, matches: Matches) -> Bindings:
    """The local names each import of the package binds."""
    objects: set[str] = set()
    named: dict[str, str] = {}
    for m in _SPECIFIER.finditer(text):
        if not matches(m.group(2)):
            continue
        head = m.group(0).lstrip()
        before = text[max(0, m.start() - _WINDOW) : m.start()]
        if head.startswith("require"):
            t = _REQUIRE_TARGET.search(before[-200:])
            if t is None:
                continue
            if t.group(1).startswith("{"):
                named |= _named(t.group(1), require=True)
            else:
                objects.add(t.group(1))
        elif head.startswith("from"):
            at = before.rfind("import")
            clause = before[at + len("import") :].strip().removesuffix("from").strip() if at >= 0 else ""
            if any(c in clause for c in ";'\""):
                continue
            clause = clause.removeprefix("type ").strip()
            if clause.startswith("*"):
                objects.add(clause.split()[-1])
                continue
            default = clause.split("{")[0].strip().rstrip(",").strip()
            if re.fullmatch(_NAME, default):
                objects.add(default)
            named |= _named(clause, require=False)
    return Bindings(frozenset(objects), named)


def api_names(text: str, matches: Matches) -> set[str]:
    """The package's names this file uses: members read on a package object, and the names it imports."""
    b = bindings(text, matches)
    found = set(b.named.values())
    if b.objects:
        member = re.compile(rf"(?<![\w$.])(?:{'|'.join(map(re.escape, sorted(b.objects)))})\s*(?:\?\.|\.)\s*({_NAME})")
        found |= {m.group(1) for m in member.finditer(js_source.code_only(text))}
        found |= {m.group(3) for m in _BRACKET.finditer(text) if m.group(1) in b.objects}
    return found - _KEYWORDS


def calls(text: str, matches: Matches) -> tuple[set[str], set[str]]:
    """(calls of the package made with `await`, made without), keyed the same in every file: `call default` for the
    package object itself, `member <name>` for a member of it, `call <exported name>` for a named import."""
    b = bindings(text, matches)
    awaited: set[str] = set()
    plain: set[str] = set()
    if not (b.objects or b.named):
        return awaited, plain
    code = js_source.code_only(text)
    for m in _CALL.finditer(code):
        first, member = m.group(1), m.group(2)
        if first in b.objects:
            key = f"member {member}" if member else "call default"
        elif first in b.named and not member:
            key = f"call {b.named[first]}"
        else:
            continue
        (awaited if _AWAITED.search(code, max(0, m.start() - 16), m.start()) else plain).add(key)
    return awaited, plain


def _form(before: str, kind: str) -> str:
    """The shape of one import of the package: default, named, namespace, type, side-effect, require-*, dynamic."""
    if kind == "dynamic":
        return "dynamic"
    if kind.startswith("require"):
        read = kind.removeprefix("require")  # ` .default` when a member is read straight off require()
        m = _REQUIRE_TARGET.search(before[-200:])
        if m is None:
            return f"require-expression{read}"
        return ("require-destructured" if m.group(1).startswith("{") else "require-default") + read
    at = before.rfind("import")
    clause = before[at + len("import") :].strip() if at >= 0 else ""
    if any(c in clause for c in ";'\""):
        clause = ""
    clause = clause.removesuffix("from").strip()
    if not clause:
        return "side-effect"
    if clause.startswith(("type ", "type{")):
        return "type"
    if clause.startswith("*"):
        return "namespace"
    if clause.startswith("{"):
        return "named"
    return "default+named" if "{" in clause else "default"


def import_forms(text: str, matches: Matches) -> set[str]:
    """The forms of every import in `text` whose specifier `matches`."""
    forms: set[str] = set()
    for m in _SPECIFIER.finditer(text):
        if not matches(m.group(2)):
            continue
        head = m.group(0).lstrip()
        spec = m.group(2).removesuffix(".js")
        if head.startswith("require"):
            kind, before = "require", text[max(0, m.start() - _WINDOW) : m.start()]
            read = _REQUIRE_MEMBER.match(text, m.end())
            if read is not None:
                kind = f"require .{read.group(1)}"
        elif head.startswith("import("):
            kind, before = "dynamic", ""
        elif head.startswith("from"):
            kind, before = "static", text[max(0, m.start() - _WINDOW) : m.start()]
        else:
            kind, before = "static", ""  # `import 'pkg'`: a side-effect import
        forms.add(f"{_form(before, kind)} {spec}")
    return forms


def removed(base: str, new: str, matches: Matches) -> Removed:
    """What the edit of one importer took away: API names gone from the whole file, import forms gone, and calls
    it now awaits and no longer makes without `await`."""
    awaited_new, plain_new = calls(new, matches)
    _, plain_base = calls(base, matches)
    unawaited = {f"unawaited {k}" for k in (plain_base - plain_new) & awaited_new}
    return Removed(
        frozenset(api_names(base, matches) - identifiers(new)),
        frozenset((import_forms(base, matches) - import_forms(new, matches)) | unawaited),
    )


def still_uses(text: str, gone: Removed, matches: Matches) -> list[str]:
    """What an untouched importer still uses of `gone` (sorted, for the finding's detail); empty when nothing."""
    names = sorted(gone.names & identifiers(text)) if gone.names else []
    forms = sorted(gone.forms & import_forms(text, matches)) if gone.forms else []
    waits = sorted(f for f in gone.forms if f.startswith("unawaited "))
    plain = {f"unawaited {k}" for k in calls(text, matches)[1]} if waits else set()
    return [*names, *(f"import form {f}" for f in forms), *(f"{f} (now awaited)" for f in waits if f in plain)]
