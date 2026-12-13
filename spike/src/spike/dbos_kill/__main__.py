"""CLI: python -m spike.dbos_kill {harness | threads | worker <id>}."""

import asyncio
import json
import sys

from spike.dbos_kill import harness, threads, worker


def main(argv: list[str]) -> None:
    match argv:
        case ["harness"]:
            print(json.dumps(harness.run_all(), indent=1))
        case ["threads"]:
            print(json.dumps(asyncio.run(threads.probe())))
        case ["worker", wf_id]:
            asyncio.run(worker.run(wf_id))
        case _:
            raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
