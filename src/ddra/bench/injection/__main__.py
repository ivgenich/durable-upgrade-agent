"""`python -m ddra.bench.injection ...`: the same as `ddra-bench injection ...`, usable before the CLI is wired."""

import argparse
import sys

from ddra.bench.injection import cli


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m ddra.bench.injection")
    cli.add_parser(parser.add_subparsers(dest="command", required=True))
    return cli.main(parser.parse_args(["injection", *sys.argv[1:]]))


if __name__ == "__main__":
    sys.exit(main())
