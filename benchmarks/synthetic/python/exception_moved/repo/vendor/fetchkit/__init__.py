"""fetchkit 3.0.0

BREAKING: `fetchkit.NotFound` is gone. A missing resource raises `fetchkit.errors.HTTPNotFound`,
a subclass of `fetchkit.errors.HTTPError` (which every other status error raises).
"""

from fetchkit import errors

__version__ = "3.0.0"
__all__ = ["errors", "get"]

_STORE: dict[str, object] = {}


def get(url: str) -> object:
    if url.startswith("http://broken"):
        raise errors.HTTPError(500, url)
    if url not in _STORE:
        raise errors.HTTPNotFound(404, url)
    return _STORE[url]


def put(url: str, value: object) -> None:
    _STORE[url] = value
