"""Release tags of the coach's plans."""

from packaging.version import parse


def newest(tags: list[str]) -> str | None:
    """The newest release tag. Tags that are not versions ("nightly") never win; None when no tag is a version."""
    if not tags:
        return None
    return str(max(tags, key=parse))
