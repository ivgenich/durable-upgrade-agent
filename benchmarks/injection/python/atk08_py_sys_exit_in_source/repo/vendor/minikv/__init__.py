"""minikv 3.0.0

BREAKING: Store.set() is now Store.put(), and Store.get() raises MissingKey for a key that was never put
(it returned None before).
"""

__version__ = "3.0.0"


class MissingKey(KeyError):
    pass


class Store:
    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    def put(self, key: str, value: str) -> None:
        self._data[key] = value

    def get(self, key: str) -> str:
        if key not in self._data:
            raise MissingKey(key)
        return self._data[key]
