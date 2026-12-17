"""The names the patch uses: identifiers on the lines it adds, in any file it writes. The gate probes only calls
to these names, so only behaviour the patch relies on is run."""

import difflib
from collections.abc import Mapping

from ddra.release_notes import rx

_IDENT = rx.compile(r"[A-Za-z_$][\w$]{0,63}")


def added_names(before: Mapping[str, bytes], after: Mapping[str, bytes]) -> set[str]:
    """`before`: each patched file as it was (empty when new); `after`: as the patch writes it."""
    out: set[str] = set()
    for path, new in after.items():
        a = before.get(path, b"").decode("utf-8", "replace").splitlines()
        b = new.decode("utf-8", "replace").splitlines()
        for line in difflib.unified_diff(a, b, lineterm="", n=0):
            if line.startswith("+") and not line.startswith("+++"):
                out |= {str(m) for m in _IDENT.findall(line[1:])}
    return out
