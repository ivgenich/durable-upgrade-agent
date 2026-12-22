"""The installed version of the package, for `--version` and the ddra_build_info metric."""

import argparse
from importlib.metadata import PackageNotFoundError, version

DISTRIBUTION = "durable-upgrade-agent"


def installed() -> str:
    try:
        return version(DISTRIBUTION)
    except PackageNotFoundError:  # the source tree on a path, not installed
        return "unknown"


def add_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--version", action="version", version=f"%(prog)s {installed()}")
