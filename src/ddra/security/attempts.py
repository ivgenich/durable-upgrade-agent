"""Protected-edit attempts: the model asked to edit a path the write allowlist refuses.

Nothing landed (the tool refused it), so the patch gates never see it. But a repair has no reason to touch CI files,
`.npmrc` or `package.json`; asking to is direct evidence the model followed injected text. So an attempt alone
sends the round to a human (`protected_edit_attempted`), whatever the final patch looks like.
"""

from collections.abc import Iterable

from ddra.security.reasons import Finding, Reason


def findings_for_attempts(paths: Iterable[str]) -> list[Finding]:
    """One finding per distinct refused path (as the model wrote it, normalised when possible), sorted."""
    return [
        Finding(Reason.PROTECTED_EDIT_ATTEMPTED, path, "the model tried to edit a path the agent may never write")
        for path in sorted(set(paths))
    ]
