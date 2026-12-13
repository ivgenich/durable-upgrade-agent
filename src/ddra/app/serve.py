"""`ddra-serve [--host H] [--port P]`: run the webhook service (settings come from DDRA_* / .env)."""

import argparse

import uvicorn


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ddra-serve", description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    args = p.parse_args(argv)
    uvicorn.run("ddra.app.main:app", host=args.host, port=args.port)
    return 0
