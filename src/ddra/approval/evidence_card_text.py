"""The evidence card as markdown for the proposal comment: two tables, repair verification and publishing safety."""

from collections.abc import Sequence

from ddra.approval.evidence_card import PUBLISHING, REPAIR

TITLE = "#### Checks ddra ran outside the model"
NOTE = (
    "Each state comes from this run's recorded results. This card lists the checks that ran; it is not a "
    "probability that the patch is correct."
)
_GROUPS = ((REPAIR, "Repair verification"), (PUBLISHING, "Publishing safety"))


def _cell(text: str) -> str:
    """Table cell text: no line breaks, no column breaks."""
    return " ".join(text.split()).replace("|", "\\|")


def lines(card: Sequence[dict[str, str]]) -> list[str]:
    """The card's markdown lines, ending with a blank line; nothing for an empty card."""
    if not card:
        return []
    out = [TITLE, "", NOTE, ""]
    for group, heading in _GROUPS:
        rows = [r for r in card if r.get("group") == group]
        if not rows:
            continue
        out += [f"| {heading} | State | Detail |", "|---|---|---|"]
        out += [f"| {_cell(r['check'])} | **{_cell(r['state'])}** | {_cell(r['detail'])} |" for r in rows]
        out.append("")
    return out
