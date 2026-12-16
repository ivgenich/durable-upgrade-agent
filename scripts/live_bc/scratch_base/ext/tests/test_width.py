import unittest

from ext.width import table_width


class Width(unittest.TestCase):
    def test_the_width_is_capped(self) -> None:
        self.assertLessEqual(table_width(50), 50)

    def test_the_width_is_positive(self) -> None:
        self.assertGreater(table_width(), 0)
