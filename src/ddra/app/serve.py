"""`ddra-serve [--host H] [--port P] [--log-file PATH]`: run the service (webhooks, or polling with DDRA_INGEST=poll).

Settings come from DDRA_* (and ANTHROPIC_API_KEY) in the environment, then `.env`, then ~/.config/ddra/ddra.env.
`--log-file` writes every log line to a file that rotates at 10 MB (5 kept), as the launchd agent does.
"""

import argparse
from collections.abc import Callable
from pathlib import Path
from typing import Any

import uvicorn

from ddra.app.logs import rotating_config


def main(argv: list[str] | None = None, *, run: Callable[..., Any] = uvicorn.run) -> int:
    p = argparse.ArgumentParser(prog="ddra-serve", description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--log-file", type=Path, default=None)
    args = p.parse_args(argv)
    extra: dict[str, Any] = {}
    if args.log_file is not None:
        extra["log_config"] = rotating_config(args.log_file.expanduser())
    run("ddra.app.main:create_app", factory=True, host=args.host, port=args.port, **extra)
    return 0
