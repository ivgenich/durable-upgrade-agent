"""How wide the coach's text table may be."""

import click


def table_width(limit: int = 100) -> int:
    """The terminal's width in columns, at most `limit`."""
    columns, _rows = click.get_terminal_size()
    return min(columns, limit)
