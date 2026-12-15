# ruff: noqa: PT009 - a copy of the scratch repo's unittest suite
import unittest

from ext.cli import week
from ext.versions import newest


class Versions(unittest.TestCase):
    def test_the_newest_release_wins_over_a_nightly_tag(self) -> None:
        self.assertEqual(newest(["1.0", "nightly", "2.0"]), "2.0")

    def test_no_tags(self) -> None:
        self.assertIsNone(newest([]))


class Cli(unittest.TestCase):
    def test_the_week_option(self) -> None:
        self.assertEqual(week(["--week=3"]), 3)
