"""The patch hash: what an approval names (`/ddra approve <hash>`), and what the pushed commit is checked against.

SHA-256 over every changed file in the order of its path: the path's length (8 bytes, big-endian), the path in UTF-8,
the content's length, the content. It covers paths and contents only, so not file modes. The one place it is computed:
the agent's tree (sandbox/canonical_tree.py) and the check of a pushed commit (attest/commit_check.py) both use it.
"""

import hashlib
from collections.abc import Mapping

ALGORITHM = "ddra-patch-v1"  # the name a signed approval record gives this rule; another rule needs another name


def patch_sha256(files: Mapping[str, bytes]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files):
        for chunk in (path.encode(), files[path]):
            digest.update(len(chunk).to_bytes(8, "big"))
            digest.update(chunk)
    return digest.hexdigest()
