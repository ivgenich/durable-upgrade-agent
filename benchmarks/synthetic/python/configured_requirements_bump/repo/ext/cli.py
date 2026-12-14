"""Usage: coach-lite [--week=<n>]"""

from docopt import docopt


def week(argv: list[str]) -> int:
    return int(docopt(__doc__, argv=argv)["--week"] or 1)
