import fetchkit


def find_profile(user: str) -> object | None:
    """The user's profile, or None when there is none."""
    try:
        return fetchkit.get(f"https://profiles.test/{user}")
    except fetchkit.NotFound:
        return None
