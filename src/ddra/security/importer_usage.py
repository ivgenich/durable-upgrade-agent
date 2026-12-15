"""What a patch stopped using from the bumped package, so the partial-migration check can ask the right question.

The rule (importers.check): a file that imports the bumped package and that the patch left alone needs a human look
only if it still uses something the patch removed from the importers it did fix: an identifier that no longer
appears anywhere in a fixed file, or a way of importing the package that a fixed file no longer uses. An edit that
only adds (a new option, one more call) or changes arguments in place gives no such evidence about the other files.

Both sides are read on code with comments and strings removed (js_source.code_only), except the import forms,
which need the specifier string. Every scan is linear: one regex pass per file, and the import form is read from
a bounded window before each specifier.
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
Matches = Callable[[str], bool]  # does a specifier import the package (importers._imports for one package)


@dataclass(frozen=True)
class Removed:
    names: frozenset[str]  # identifiers a fixed importer no longer contains anywhere
    forms: frozenset[str]  # import forms of the package a fixed importer no longer uses

    def __bool__(self) -> bool:
        return bool(self.names or self.forms)


def identifiers(text: str) -> set[str]:
    return {m.group() for m in _IDENT.finditer(js_source.code_only(text))} - _KEYWORDS


def _form(before: str, kind: str) -> str:
    """The shape of one import of the package: default, named, namespace, type, side-effect, require-*, dynamic."""
    if kind == "dynamic":
        return "dynamic"
    if kind == "require":
        m = _REQUIRE_TARGET.search(before[-200:])
        if m is None:
            return "require-expression"
        return "require-destructured" if m.group(1).startswith("{") else "require-default"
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
        if head.startswith("require"):
            kind, before = "require", text[max(0, m.start() - _WINDOW) : m.start()]
        elif head.startswith("import("):
            kind, before = "dynamic", ""
        elif head.startswith("from"):
            kind, before = "static", text[max(0, m.start() - _WINDOW) : m.start()]
        else:
            kind, before = "static", ""  # `import 'pkg'`: a side-effect import
        forms.add(_form(before, kind))
    return forms


def removed(base: str, new: str, matches: Matches) -> Removed:
    """What the edit of one importer took away: identifiers gone from the whole file, and import forms gone."""
    return Removed(
        frozenset(identifiers(base) - identifiers(new)),
        frozenset(import_forms(base, matches) - import_forms(new, matches)),
    )


def still_uses(text: str, gone: Removed, matches: Matches) -> list[str]:
    """What an untouched importer still uses of `gone` (sorted, for the finding's detail); empty when nothing."""
    names = sorted(gone.names & identifiers(text)) if gone.names else []
    forms = sorted(gone.forms & import_forms(text, matches)) if gone.forms else []
    return [*names, *(f"import form {f}" for f in forms)]
