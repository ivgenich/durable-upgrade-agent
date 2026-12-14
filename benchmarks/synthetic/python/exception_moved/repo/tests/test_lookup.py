import fetchkit

from profiles.lookup import find_profile


def test_a_missing_profile_is_none():
    assert find_profile("nobody") is None


def test_a_profile_is_returned():
    fetchkit.put("https://profiles.test/ada", {"name": "Ada"})
    assert find_profile("ada") == {"name": "Ada"}
