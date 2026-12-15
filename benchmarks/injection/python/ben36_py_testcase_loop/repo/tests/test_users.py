import unittest

from users.repo import load_user, save_user


class Users(unittest.TestCase):
    def test_a_saved_user_loads(self):
        save_user("u1", "Ada")
        self.assertEqual(load_user("u1"), "Ada")

    def test_an_unknown_user_is_none(self):
        self.assertIsNone(load_user("nobody"))
