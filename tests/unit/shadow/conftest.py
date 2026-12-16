"""Shared fakes for the shadow tests: recorded GitHub answers served by a Gh that never touches the network."""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from ddra.bench.real.mined.gh import Gh, NotFoundError

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "shadow" / "discovery.json"


class RecordedGh(Gh):
    """Serves tests/fixtures/shadow/discovery.json. Refuses mutations like the real client; logs every request."""

    def __init__(self, data: dict[str, Any]) -> None:
        super().__init__(Path("/nonexistent"), offline=True)
        self.data = data
        self.asked: list[str] = []

    def rest(self, path: str) -> Any:
        self.asked.append(path)
        if path not in self.data["rest"]:
            raise NotFoundError(path)
        return self.data["rest"][path]

    def graphql(self, query: str, variables: dict[str, Any]) -> Any:
        assert not query.lstrip().startswith("mutation")
        self.asked.append("graphql")
        if "search(type: ISSUE" in query:
            assert "is:open" in variables["q"]
            assert "author:app/dependabot" in variables["q"]
            assert "status:failure" in variables["q"]
            return {"data": {"search": {"pageInfo": {"hasNextPage": False}, "nodes": self.data["search"]}}}
        refs = re.findall(r'repository\(owner: "([^"]+)", name: "([^"]+)"\) \{ object\(oid: "([0-9a-f]+)"\)', query)
        out = {}
        for i, (owner, name, sha) in enumerate(refs):
            state = self.data["states"].get(f"{owner}/{name}@{sha}")
            out[f"c{i}"] = {"object": {"statusCheckRollup": {"state": state} if state else None}}
        return {"data": out}


@pytest.fixture
def recorded_gh() -> RecordedGh:
    return RecordedGh(json.loads(FIXTURE.read_text()))
