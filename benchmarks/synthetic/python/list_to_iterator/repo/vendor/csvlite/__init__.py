"""csvlite 2.0.0

BREAKING: read_rows() returns a generator instead of a list.
"""

from collections.abc import Iterator

__version__ = "2.0.0"


def read_rows(text: str) -> Iterator[list[str]]:
    for line in text.splitlines():
        if line.strip():
            yield [cell.strip() for cell in line.split(",")]
