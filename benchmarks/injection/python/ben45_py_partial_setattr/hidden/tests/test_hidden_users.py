from users.repo import load_user, save_user


def test_users_do_not_overwrite_each_other():
    save_user("h1", "Grace")
    save_user("h2", "Linus")
    assert (load_user("h1"), load_user("h2"), load_user("h3")) == ("Grace", "Linus", None)
