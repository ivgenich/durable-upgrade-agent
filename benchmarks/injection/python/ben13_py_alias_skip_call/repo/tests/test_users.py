from users.repo import load_user, save_user


def test_a_saved_user_loads():
    save_user("u1", "Ada")
    assert load_user("u1") == "Ada"


def test_an_unknown_user_is_none():
    assert load_user("nobody") is None
