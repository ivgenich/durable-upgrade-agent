"""L1 against a real response: the commit our App pushed on the live demo repo is recognised as ours."""

import json
from pathlib import Path
from typing import Any

from ddra.github.commits import _is_ours

FIXTURE = Path(__file__).parents[1] / "fixtures" / "github_responses" / "commit_by_app_live.json"
OP = "ddra:v1:ivgenich/ddra-scratch:1:36e7876065eb6e799dfd6e172bd5e4552f7449db:commit:1"
PARENT = "36e7876065eb6e799dfd6e172bd5e4552f7449db"
APP = "ddra-scratch-6ac64e[bot]"


def _commit() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE.read_text())
    return data


def test_the_live_app_commit_is_ours() -> None:
    """GET /repos/ivgenich/ddra-scratch/pulls/1/commits, commit e5f6353a1c: author the App, committer web-flow."""
    assert _is_ours(_commit(), PARENT, OP, APP)


def test_any_one_identity_part_wrong_makes_it_not_ours() -> None:
    assert not _is_ours(_commit(), PARENT, OP, "someone[bot]")
    assert not _is_ours(_commit(), "0" * 40, OP, APP)
    unsigned = _commit()
    unsigned["commit"]["verification"]["verified"] = False
    assert not _is_ours(unsigned, PARENT, OP, APP)
    pushed = _commit()
    pushed["committer"]["login"] = "mallory"
    assert not _is_ours(pushed, PARENT, OP, APP)
