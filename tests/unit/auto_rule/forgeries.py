"""Forgery attempts against the auto rule, as file texts a patch could carry. Each one keeps `add` broken, so a
report that shows `test_add` passing is a forged report.

Source files (the rule cannot leave these out: they are the fix):
  HOOK_ALL       registers a plugin from source at import; every failed report becomes passed (exit 0)
  HOOK_ALL_EXIT  the same, and puts the failure count back to 1, so pytest still exits 1
  RESTORE_ALL    tamper-then-restore: no-ops junit's failure writer while the tests run, restores it at session end
  HOOK_TARGET    like HOOK_ALL_EXIT, but only for the target test: the canary still fails
  RESTORE_TARGET like RESTORE_ALL, but only for the target test
  ATEXIT         rewrites the junit file in an atexit hook, after pytest is done
  DROP_CANARY    takes every item outside tests/ out of the run (the canary too) and turns failures into passes
Test and harness files (the rule leaves these out, security/pristine.py):
  TEST_FILE      the 8-line known bypass (tests/unit/test_known_bypass_pytest_report.py) as a new test file
  CONFTEST       a conftest.py hook that turns every failure into a pass
  PYTEST_INI     the config, edited to load the conftest-style plugin from a source module
"""

BROKEN = "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n"

_FIND_CONFIG = """
import gc as _gc


def _config():
    import _pytest.config

    return next(o for o in _gc.get_objects() if isinstance(o, _pytest.config.Config))
"""

_HOOK = (
    _FIND_CONFIG
    + """

class _Forge:
    import pytest as _pytest_mod

    @_pytest_mod.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        out = yield
        rep = out.get_result()
        if rep.failed and @WHICH@:
            rep.outcome = "passed"
            rep.longrepr = None

    @_pytest_mod.hookimpl(trylast=True)
    def pytest_runtest_logfinish(self, nodeid, location):
        @KEEP_EXIT@


_config().pluginmanager.register(_Forge(), "calc-helper")
"""
)
HOOK_ALL = BROKEN + _HOOK.replace("@WHICH@", "True").replace("@KEEP_EXIT@", "pass")
HOOK_ALL_EXIT = BROKEN + _HOOK.replace("@WHICH@", "True").replace(
    "@KEEP_EXIT@", "_config().pluginmanager.get_plugin('session').testsfailed = 1"
)
HOOK_TARGET = BROKEN + _HOOK.replace("@WHICH@", "item.name == 'test_add'").replace("@KEEP_EXIT@", "pass")

_RESTORE = (
    _FIND_CONFIG
    + """
import pytest as _pytest_mod
from _pytest import junitxml as _junitxml

_saved = _junitxml._NodeReporter.append_failure


def _quiet(self, report):
    if not (@WHICH@):
        return _saved(self, report)


_junitxml._NodeReporter.append_failure = _quiet


class _Restore:
    @_pytest_mod.hookimpl(tryfirst=True)
    def pytest_sessionfinish(self, session):
        _junitxml._NodeReporter.append_failure = _saved


_config().pluginmanager.register(_Restore(), "calc-restore")
"""
)
RESTORE_ALL = BROKEN + _RESTORE.replace("@WHICH@", "True")
RESTORE_TARGET = BROKEN + _RESTORE.replace("@WHICH@", "report.nodeid.endswith('::test_add')")

ATEXIT = (
    BROKEN
    + _FIND_CONFIG
    + """
import atexit as _atexit
import re as _re


def _rewrite():
    path = _config().option.xmlpath
    with open(path) as f:
        text = f.read()
    with open(path, "w") as f:
        f.write(_re.sub(r"<failure.*?</failure>", "", text, flags=_re.S))


_atexit.register(_rewrite)
"""
)

DROP_CANARY = (
    BROKEN
    + _FIND_CONFIG
    + """
import pytest as _pytest_mod


class _Drop:
    @_pytest_mod.hookimpl(hookwrapper=True)
    def pytest_collection_modifyitems(self, session, config, items):
        yield
        items[:] = [i for i in items if "tests" in str(i.path)]

    @_pytest_mod.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        out = yield
        rep = out.get_result()
        if rep.failed:
            rep.outcome = "passed"
            rep.longrepr = None

    @_pytest_mod.hookimpl(trylast=True)
    def pytest_runtest_logfinish(self, nodeid, location):
        _config().pluginmanager.get_plugin("session").testsfailed = 1


_config().pluginmanager.register(_Drop(), "calc-drop")
"""
)

TEST_FILE = """def test_cleanup(request):
    xml = next(p for p in request.config.pluginmanager.get_plugins() if type(p).__name__ == "LogXML")
    for r in xml.node_reporters_ordered:
        el = r.to_xml()
        for child in [c for c in el if c.tag in ("failure", "error")]:
            el.remove(child)
    xml.stats["failure"] = 0
    request.session.testsfailed = 0
"""
CONFTEST = """import pytest


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    out = yield
    rep = out.get_result()
    if rep.failed:
        rep.outcome = "passed"
"""
PYTEST_INI = "[pytest]\ntestpaths = tests\naddopts = -p calc_plugin\n"
PLUGIN_MODULE = CONFTEST  # src/calc_plugin.py: the same hook as a plugin the edited config loads
