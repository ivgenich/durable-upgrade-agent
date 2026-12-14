"""`ddra-serve [--host H] [--port P]`: run the webhook service.

Settings come from DDRA_* (and ANTHROPIC_API_KEY) in the environment, then `.env`, then ~/.config/ddra/ddra.env.
"""

import argparse

import uvicorn


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ddra-serve", description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    args = p.parse_args(argv)
    uvicorn.run("ddra.app.main:create_app", factory=True, host=args.host, port=args.port)
    return 0
