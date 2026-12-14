"""slugkit 2.0.0

BREAKING: the `sep` keyword is now `separator`, and it is keyword-only.
"""

import re

__version__ = "2.0.0"


def slugify(text: str, *, separator: str = "-") -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return separator.join(words)
