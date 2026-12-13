"""Run the fake out of process: `python -m tests.fakes.serve --port N` (127.0.0.1 only)."""

import argparse

import uvicorn

from tests.fakes.asgi import FakeGitHubASGI
from tests.fakes.server import FakeGitHub


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="FakeGitHub over HTTP for kill-matrix tests")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--seed", type=int, default=0, help="seed for fault probabilities and delivery ids")
    parser.add_argument("--author", default="ddra-app[bot]", help="login recorded as the commit/comment author")
    args = parser.parse_args(argv)
    app = FakeGitHubASGI(FakeGitHub(seed=args.seed, author=args.author))
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
