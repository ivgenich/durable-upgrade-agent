"""The proposal comment: the patch as a diff plus its hash, found or posted once per (run, patch), never blind."""

import re
from typing import Any

import psycopg

from ddra.approval import proposal_warning, summary_scope
from ddra.core.diff import MAX_CHARS, cap, visible
from ddra.github.client import GitHubClient
from ddra.github.observe import list_all

HASH_PREFIX_MIN = 12


def marker(run_id: str, patch_sha256: str) -> str:
    return f"<!-- ddra:proposal run={run_id} sha={patch_sha256} -->"


MAX_SUMMARY_CHARS = 1_500
COMMENT_MAX_CHARS = 65_536  # GitHub rejects a longer comment body
_CUT = "\n... (cut to fit GitHub's comment limit)"


def _fence(text: str) -> str:
    """A code fence longer than any backtick run inside `text`, so repo or model content cannot close it."""
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _summary(text: str) -> str:
    text = visible(text)
    return text if len(text) <= MAX_SUMMARY_CHARS else text[:MAX_SUMMARY_CHARS] + "\n... (cut)"


def fenced_block(text: str, info: str) -> list[str]:
    """`text` as one fenced code block: inside it, nothing renders as markdown or HTML."""
    fence = _fence(text)
    return [f"{fence}{info}", text.rstrip("\n"), fence]


def render(
    run_id: str,
    patch_sha256: str,
    diff_text: str,
    *,
    summary: str = "",
    notice: str = "",
    warnings: list[dict[str, Any]] | None = None,
) -> str:
    """The comment body. The marker is the first line and nothing else in the body is outside our own text: the
    real diff comes first and expanded, and the model's summary (untrusted) is shown only inside its own fence.
    `warnings` (verification.warnings) go right under the title, above the hash and the approve line. They are
    not part of what the hash covers: `patch_sha256` is the patch's own hash, and the warning is computed from
    that patch."""
    short = patch_sha256[:HASH_PREFIX_MIN]
    top = [marker(run_id, patch_sha256), "### ddra: proposed repair (not pushed yet)", ""]
    rest = [
        f"`patch_sha256`: `{patch_sha256}`",
        "",
        "Nothing is pushed until someone with write access replies with exactly:",
        "",
        f"    /ddra approve {short}",
        "",
        "Reply `/ddra reject` to stop this run before it is approved."
        " An approval counts only for this hash and the current PR head.",
        "",
        *([f"**Note:** {notice}", ""] if notice else []),  # our own text (verification.outcomes), never the model's
        "#### Patch (exactly what would be pushed)",
        "",
        *fenced_block(cap(visible(diff_text), MAX_CHARS), "diff"),  # escapes can lengthen it: cap again
    ]
    # RA-03: the warnings get the room the hash, the approve line and the diff leave (joining newlines, final one).
    room = COMMENT_MAX_CHARS - len("\n".join(top + rest)) - 2
    lines = top + proposal_warning.block(warnings or [], room) + rest
    if summary.strip():
        head = ["", "#### The agent's own summary (model-written, unverified; the patch above is what counts)", ""]
        text = _summary(summary) + visible(summary_scope.note(summary, diff_text))
        room = COMMENT_MAX_CHARS - len("\n".join(lines + head)) - 2  # the joining newline and the final one
        block = _fitted_block(text, "text", room)
        if len("\n".join(block)) <= room:  # no room left even for a cut block: the summary is left out
            lines += head + block
    return "\n".join(lines) + "\n"


def _fitted_block(text: str, info: str, room: int) -> list[str]:
    """fenced_block(text), with the text cut so the block takes at most `room` characters (R1-05: a long list of
    changed files in the summary note could push the body past GitHub's limit, and the post would fail)."""
    block = fenced_block(text, info)
    over = len("\n".join(block)) - room
    if over <= 0:
        return block
    keep = max(0, len(text) - over - len(_CUT) - 16)  # 16: room for a longer fence on each side
    return fenced_block(text[:keep] + _CUT, info)


def find_proposal(
    gh: GitHubClient, repo: str, pr: int, run_id: str, patch_sha256: str, *, author: str | None = None
) -> dict[str, Any] | None:
    """Our proposal comment for this run and patch: the marker on its first line, posted by our bot login.

    `author` is required: without it any Bot could plant a comment that we would then treat as ours.
    """
    if not author:
        raise ValueError("the service's bot login is required to recognise its own proposal (set the App slug)")
    tag = marker(run_id, patch_sha256)
    for comment in list_all(gh, f"/repos/{repo}/issues/{pr}/comments"):
        login = str((comment.get("user") or {}).get("login", ""))
        if str(comment.get("body", "")).startswith(tag) and login == author:
            return comment
    return None


def _find_or_post(gh: GitHubClient, repo: str, pr: int, run_id: str, patch_sha256: str, body: str, author: str) -> int:
    found = find_proposal(gh, repo, pr, run_id, patch_sha256, author=author)
    if found is not None:
        return int(found["id"])
    created = gh.post(f"/repos/{repo}/issues/{pr}/comments", {"body": body})
    return int(created["id"])


def post_once(
    gh: GitHubClient,
    repo: str,
    pr: int,
    run_id: str,
    patch_sha256: str,
    body: str,
    *,
    author: str | None = None,
    lock_conn: psycopg.Connection[Any] | None = None,
) -> int:
    """Reconcile by marker first, then post. On an unclear answer the caller calls this again; never post blind.

    `author` is the service's bot login (required). With `lock_conn`, find + post run under a Postgres advisory
    lock keyed on the run id, so two processes cannot both find nothing and both post.
    """
    if not body.startswith(marker(run_id, patch_sha256)):
        raise ValueError("proposal body must start with its marker; build it with render()")
    if not author:
        raise ValueError("the service's bot login is required to recognise its own proposal (set the App slug)")
    if lock_conn is None:
        return _find_or_post(gh, repo, pr, run_id, patch_sha256, body, author)
    with lock_conn.transaction():
        lock_conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"ddra:proposal:{run_id}",))
        return _find_or_post(gh, repo, pr, run_id, patch_sha256, body, author)
