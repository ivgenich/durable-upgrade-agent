"""Test doubles for the sandbox sweep: a docker CLI over in-memory resources, and a repair_runs-only connection."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import cast

from ddra.publish.ledger import Conn
from ddra.sandbox.docker_runner import LABEL, RUN_LABEL_KEY, Completed


@dataclass
class FakeDocker:
    """Answers ps / volume ls / network ls / inspect / rm the way the docker CLI does, and records every removal."""

    containers: dict[str, dict[str, object]] = field(default_factory=dict)  # id -> inspect JSON
    volumes: dict[str, dict[str, object]] = field(default_factory=dict)  # name -> inspect JSON
    networks: dict[str, dict[str, object]] = field(default_factory=dict)  # id -> inspect JSON
    removed: list[str] = field(default_factory=list)

    def add_container(self, cid: str, name: str, created: str, run_key: str | None = None) -> None:
        labels = {"ddra": "1", **({RUN_LABEL_KEY: run_key} if run_key else {})}
        self.containers[cid] = {"Id": cid, "Name": f"/{name}", "Created": created, "Config": {"Labels": labels}}

    def add_volume(self, name: str, created: str, run_key: str | None = None) -> None:
        labels = {"ddra": "1", **({RUN_LABEL_KEY: run_key} if run_key else {})}
        self.volumes[name] = {"Name": name, "CreatedAt": created, "Labels": labels}

    def add_network(self, nid: str, name: str, created: str, run_key: str | None = None) -> None:
        labels = {"ddra": "1", **({RUN_LABEL_KEY: run_key} if run_key else {})}
        self.networks[nid] = {"Id": nid, "Name": name, "Created": created, "Labels": labels}

    def __call__(self, args: list[str]) -> Completed:
        match args:
            case ["ps", "-aq", "--no-trunc", "--filter", f] if f == f"label={LABEL}":
                return _ok("\n".join(self.containers))
            case ["volume", "ls", "-q", "--filter", f] if f == f"label={LABEL}":
                return _ok("\n".join(self.volumes))
            case ["network", "ls", "-q", "--no-trunc", "--filter", f] if f == f"label={LABEL}":
                return _ok("\n".join(self.networks))
            case ["network", "inspect", nid]:
                return _found(self.networks.get(nid))
            case ["network", "rm", nid]:
                net = self.networks.pop(nid, None)
                self.removed.append(str(net["Name"]) if net else nid)
                return _ok("")
            case ["container", "inspect", cid]:
                return _found(self.containers.get(cid))
            case ["volume", "inspect", name]:
                return _found(self.volumes.get(name))
            case ["rm", "-f", cid]:
                info = self.containers.pop(cid, None)
                self.removed.append(str(info["Name"]).lstrip("/") if info else cid)
                return _ok("")
            case ["volume", "rm", "-f", name]:
                self.volumes.pop(name, None)
                self.removed.append(name)
                return _ok("")
        raise AssertionError(f"unexpected docker call: {args}")


def _ok(out: str) -> Completed:
    return Completed(0, out, 0.0, timed_out=False)


def _found(info: dict[str, object] | None) -> Completed:
    return _ok(json.dumps([info])) if info is not None else Completed(1, "Error: No such object", 0.0, False)


class _Rows:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._rows


@dataclass
class FakeRuns:
    """Just the two repair_runs reads the sweep makes; run_id -> terminal."""

    runs: dict[str, bool] = field(default_factory=dict)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield

    def execute(self, sql: str, params: tuple[object, ...] = ()) -> _Rows:
        if "WHERE NOT terminal" in sql:
            return _Rows([(run_id,) for run_id, terminal in self.runs.items() if not terminal])
        key = str(params[0])
        return _Rows([(t,) for run_id, t in self.runs.items() if key == run_id or key.startswith(f"{run_id}:")])

    def as_conn(self) -> Conn:
        return cast(Conn, self)
