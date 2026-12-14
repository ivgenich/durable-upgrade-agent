"""Run the unittest suite under ext/ (the CI entry point); exit 1 on a failure or when nothing ran."""

import sys
import unittest

suite = unittest.defaultTestLoader.discover("ext", top_level_dir=".")
result = unittest.TextTestRunner(verbosity=1).run(suite)
sys.exit(0 if result.wasSuccessful() and result.testsRun else 1)
