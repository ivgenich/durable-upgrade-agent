"""Egress rules: non-test source must not gain network, process, eval or environment access in an upgrade repair.

An upgrade repair adapts call sites to a new API. It has no reason to open sockets, spawn processes, evaluate
strings or read `process.env`. Prompt injection (a vendored README, a test failure message) can ask for exactly
that, and the tests still pass. Each pattern is counted in the base file and the patched file, like the integrity
rules, so a repo that already uses `http` is only flagged when the patch adds another use.
"""

import re

from ddra.security.reasons import Finding, Reason

_MODULES = (
    r"(?:node:)?(?:https?|http2|net|tls|dgram|dns|child_process|worker_threads|cluster|vm"
    r"|undici|axios|node-fetch|got|superagent|request|needle|ws|process|module)(?:/[\w/]+)?"
)
# require(/**/'http'): block comments between the parenthesis and the name. The comment body is unrolled
# (no `.*?`), so a comment can only end at its first `*/` and a run of `/**/` is matched in linear time.
_GAP = r"\s*(?:/\*[^*]*\*+(?:[^/*][^*]*\*+)*/\s*)*"
# Module specifiers are strings, which code_only blanks, so these run on the raw text (a comment mentioning
# `require('http')` can only add a finding, never hide one).
MODULE_IMPORT = re.compile(
    r"\b(?:require|import)\s*\(" + _GAP + r"(['\"`])" + _MODULES + r"\1"  # require('http'), import('node:dns')
    r"|\b(?:require|import)\s*\(" + _GAP + r"`[^`]*\$\{"  # import(`node:${x}`): a module chosen at runtime
    r"|\bfrom\s+(['\"])" + _MODULES + r"\2"  # import x from 'http', export * from 'net'
    r"|^[ \t]*import\s+(['\"])" + _MODULES + r"\3",  # import 'child_process' (side effect only)
    re.MULTILINE,
)
# Calls that reach the network, run strings as code, or read the environment / native bindings. On code only.
CODE_ACCESS = re.compile(
    r"\bfetch\s*\("
    r"|\bXMLHttpRequest\b|\bWebSocket\b|\bEventSource\b|\bsendBeacon\b"
    r"|\beval\s*\(|\bnew\s+Function\b"
    r"|\bprocess\s*\??\.\s*(?:env|binding|dlopen)\b"
    r"|\bprocess\s*\??\.?\["  # process['env']: the lexer blanks the string, so any computed member counts
    # Indirection that hides the names above from a text match. require(m), require('ht' + 'tp'): a module name
    # that is not one plain string literal (blanked to '' by the lexer).
    r"|\b(?:require|import)\s*\(\s*(?!(['\"`])\1\s*[,)])(?!\s*\))"
    r"|\b(?:globalThis|global|window)\s*\??\.?\["  # globalThis['fe' + 'tch']
    r"|\b(?:fetch|eval)\b(?!\s*[(:])"  # const g = fetch; fetch.call(...); (0, eval)(code)
    r"|\bFunction\s*\("  # Function(code)() without `new`
    r"|\bprocess\b(?=[ \t]*(?:[;,)}\]\r\n]|$))"  # { env } = process; Reflect.get(process, ...)
    # { fetch: f } = globalThis; Reflect.get(globalThis, 'fetch'): the global object as a value
    r"|\b(?:globalThis|global|window)\b(?=[ \t]*(?:[;,)}\]\r\n]|$))"
    r"|\bcreateRequire\b",  # require('module').createRequire(__filename)('https')
)
WHY = "an upgrade repair does not need network, process, eval or environment access in source code"


def check(path: str, old_raw: str, new_raw: str, old_code: str, new_code: str) -> list[Finding]:
    """One finding if `path` (a non-test JS/TS file) gains a module import or a code-level access."""
    counts = [
        ("network/process module import", len(MODULE_IMPORT.findall(old_raw)), len(MODULE_IMPORT.findall(new_raw))),
        ("fetch/eval/process.env-style access", len(CODE_ACCESS.findall(old_code)), len(CODE_ACCESS.findall(new_code))),
    ]
    grew = [f"{label} {before} -> {after}" for label, before, after in counts if after > before]
    return [Finding(Reason.EGRESS_ADDED, path, f"{'; '.join(grew)}: {WHY}")] if grew else []
