import unittest

from ext.versions import newest


class HiddenVersions(unittest.TestCase):
    def test_versions_compare_numerically_and_odd_tags_lose(self) -> None:
        self.assertEqual(newest(["1.9", "dev-build", "1.10"]), "1.10")

    def test_only_odd_tags(self) -> None:
        self.assertIsNone(newest(["nightly"]))
