"""The package and versions a Python bump names in its title. The old version of a Renovate PR is read from the lock
later (tree.py)."""

import re

from ddra.bench.real.mined.versions import Bump

_NAME = r"(?P<pkg>[A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[A-Za-z0-9,._-]+\])?"
_DEPENDABOT = re.compile(rf"\bbump {_NAME} from v?(?P<old>[0-9]\S*) to v?(?P<new>[0-9]\S*)", re.I)
_RENOVATE = re.compile(rf"\bupdate dependency {_NAME} to (?:v|==)?(?P<new>[0-9]\S*)", re.I)


def parse(title: str) -> Bump | None:
    """The bump, or None for a title that names no single package (a group, lock file maintenance)."""
    if m := _DEPENDABOT.search(title):
        return Bump(m["pkg"], m["old"], m["new"])
    if m := _RENOVATE.search(title):
        return Bump(m["pkg"], "", m["new"])
    return None
