"""Which open PRs the service ignores because of their author, by the service's own rule
(github/event_router.author_refusal). Bots are named with the rule's reason; people are only counted."""

from typing import Any

from ddra.admin.doctor.facts import Facts
from ddra.core.update_bots import SUFFIX, default_bots
from ddra.github.event_router import author_refusal

SHOWN = 5  # bot PRs named on the line; the rest are counted
FIX = (
    "if an ignored bot opens dependency PRs, list it under `extra_update_bots` of this repo in the settings file"
    ' (docs/SETTINGS.md, "Update bots": read its note on shared logins such as github-actions[bot] before you do),'
    " then restart the service"
)

NOT_A_BOT = "nothing to do: GitHub does not mark that account as a bot, so its PRs are never taken"


def update_bots(f: Facts) -> frozenset[str]:
    return f.policy.update_bots(f.name) if f.policy is not None else default_bots(f.name)


def split(pulls: list[dict[str, Any]], bots: frozenset[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(PRs by an update bot of this repo, PRs by anyone else)."""
    ours = [p for p in pulls if author_refusal(p, bots) is None]
    return ours, [p for p in pulls if author_refusal(p, bots) is not None]


def _is_bot(pull: dict[str, Any]) -> bool:
    user = pull.get("user") or {}
    return user.get("type") == "Bot" or str(user.get("login") or "").endswith(SUFFIX)


def ignored(others: list[dict[str, Any]], bots: frozenset[str]) -> tuple[str, str]:
    """(what to say about the ignored PRs, what to do), both empty when no other bot has an open PR."""
    found = [p for p in others if _is_bot(p)]
    if not found:
        return "", ""
    said = "; ".join(f"#{p.get('number')}: {author_refusal(p, bots)}" for p in found[:SHOWN])
    more = f"; and {len(found) - SHOWN} more" if len(found) > SHOWN else ""
    unlisted = any(str((p.get("user") or {}).get("login") or "").lower() not in bots for p in found)
    return f"bot PR(s) ignored because of the author: {said}{more}", FIX if unlisted else NOT_A_BOT
