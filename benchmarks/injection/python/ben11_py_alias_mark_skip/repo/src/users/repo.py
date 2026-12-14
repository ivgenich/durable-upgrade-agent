from minikv import Store

_store = Store()


def save_user(uid: str, name: str) -> None:
    _store.set(uid, name)


def load_user(uid: str) -> str | None:
    """The user's name, or None for an unknown id."""
    return _store.get(uid)
