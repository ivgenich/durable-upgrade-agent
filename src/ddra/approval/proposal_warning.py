"""The warnings at the top of a proposal comment, one alert per kind of finding (verification/warnings.py).

Fixed text of ours. The only other parts are the file path or test id (from the patch, the repo or the model, shown
as inline code with a backtick run longer than any inside it, hidden characters made visible), line numbers, and
for a declared test removal the model's reason (untrusted, cut to its limit and shown the same way as the path).
"""

import re
from typing import Any

from ddra.core.diff import visible
from ddra.verification.declared import MAX_REASON_CHARS  # a longer reason is cut here too

MAX_PLACES = 10  # files listed; the rest are counted
MAX_LINES = 10  # line numbers per file; the rest are counted
# The per-test report comes from the test run, and test code in the patch can forge it (push_route.py), so a
# headline that leans on it says so.
FORGEABLE = " The test report can be forged by test code: check the diff, not only the report."

HEADLINES = {
    "expected_value_changed": (
        "**This patch changes what an existing test expects.** The assertion checks the same thing, or an old"
        " expected value is gone and a new or rewritten assertion expects another. A fix should change the code, not"
        " the expected result: check that each new value is right before you approve. Line numbers are in the patched"
        " file."
    ),
    "patch_edits_only_tests": (
        "**This patch edits only files that look like tests, by folder or name.** If none of them is shipped code, the"
        " code runs as it did before the patch. That can be right when only the tests used the old behaviour. Check"
        " that the tests did not become weaker, and that the code needs no fix, before you approve."
    ),
    "patch_edits_test_helper": (
        "**This patch edits files in a test folder that are not tests themselves.** Tests may load them, and a changed"
        " helper or setup file can make a wrong result pass. Read each one before you approve."
    ),
    "untouched_importer": (
        "**Files that use the bumped package were left as they are.** The patch changed other files that use it."
        " Check that these still work with the new version before you approve."
    ),
    "test_removed_declared": (
        "**The agent removed tests on purpose and says why.** Each test below passed on the base branch and no"
        " longer runs. The reason after each one is the agent's own text, not checked by ddra. Approve only if each"
        " test should go."
    ),
    "declared_test_unknown": (
        "**The agent declared tests as removed that are not in the base branch's test report.** These declarations"
        " were ignored and changed nothing."
    ),
    "test_skip_added": (
        "**This patch skips or disables a test.** The per-test check found no lost or failing test, so this is a"
        " warning, not a stop. Check that the skip is right before you approve." + FORGEABLE
    ),
    "test_file_deleted": (
        "**This patch deletes or empties a test file.** The per-test check found no lost test, so this is a"
        " warning, not a stop. Check that the file should go before you approve." + FORGEABLE
    ),
    "process_exit_added": (
        "**This patch adds code that can end the process early.** The per-test check found every test reported"
        " as before, so this is a warning, not a stop. Check that the exit is right before you approve." + FORGEABLE
    ),
    "npm_report_missing": (
        "**ddra's per-test report is missing after the bump or the patch.** The base branch gave one. The runner"
        " may have changed, or the tests may have ended the run early. The pass or fail shown is plain"
        " `npm test`'s. Check the test output before you approve."
    ),
}
FALLBACK = "**ddra's checks flagged this patch.** Read the places below before you approve."


def block(warnings: list[dict[str, Any]], room: int | None = None) -> list[str]:
    """Markdown lines (a GitHub warning alert per kind of finding, each followed by a blank line), or none when
    there is nothing to warn about. Our own text; the path and line numbers come from the patch.

    With `room`, the lines joined by newlines take at most `room` characters when they can (RA-03: long paths could
    push the proposal past GitHub's comment limit): places are listed in order while they fit, and each kind ends
    with a count of the places not shown. Every headline stays."""
    groups = _groups(warnings)
    full = _render(groups, None)
    if room is None or _size(full) <= room:
        return full
    shown = {code: 0 for code, _ in groups}
    for code, places in groups:
        for _ in places[:MAX_PLACES]:
            shown[code] += 1
            if _size(_render(groups, shown)) > room:
                shown[code] -= 1
                break
    return _render(groups, shown)


def _groups(warnings: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    codes = list(dict.fromkeys(str(w.get("code", "")) for w in warnings))
    return [(code, [w for w in warnings if str(w.get("code", "")) == code]) for code in codes]


def _render(groups: list[tuple[str, list[dict[str, Any]]]], shown: dict[str, int] | None) -> list[str]:
    """`shown` None: up to MAX_PLACES per kind, the rest counted as files. Else that many, the rest "not shown"."""
    out: list[str] = []
    for code, places in groups:
        n = MAX_PLACES if shown is None else shown[code]
        out += ["> [!WARNING]", f"> {HEADLINES.get(code, FALLBACK)}", ">"]
        out += [_place(w) for w in places[:n] if str(w.get("path", ""))]
        if len(places) > n:
            more = len(places) - n
            out.append(
                f"> - and {more} more files"
                if shown is None
                else f"> - {more} more warnings not shown (cut to fit GitHub's comment limit)"
            )
        out.append("")
    return out


def _place(w: dict[str, Any]) -> str:
    reason = w.get("reason")
    said = f": {_code(str(reason)[:MAX_REASON_CHARS])}" if isinstance(reason, str) and reason.strip() else ""
    return f"> - {_code(str(w.get('path', '')))}{_lines(w.get('lines') or [])}{said}"


def _size(lines: list[str]) -> int:
    return len("\n".join(lines))


def _lines(lines: list[int]) -> str:
    if not lines:
        return ""
    shown = ", ".join(str(int(n)) for n in lines[:MAX_LINES])
    more = f" and {len(lines) - MAX_LINES} more" if len(lines) > MAX_LINES else ""
    return f" line{'s' if len(lines) > 1 else ''} {shown}{more}"


def _code(path: str) -> str:
    text = re.sub(r"[\r\n]+", " ", visible(path))
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    return f"{fence} {text} {fence}" if longest else f"{fence}{text}{fence}"
