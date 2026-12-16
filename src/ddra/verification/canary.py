"""The harness canary: a test of ours that must fail in the run that decides the `auto` route (auto_rule.py).

A forgery that turns every failure in the report into a pass turns the canary into a pass too. So the deciding run
counts only when the report shows the canary as failed. A missing canary counts as a forgery as well.

pytest only. The canary is a plugin module at the root of the work tree (`ddra_canary_<token>.py`), loaded with
`-p ddra_canary_<token>` (the root is on PYTHONPATH in the sandbox). After collection, and after any `-k` or `-m`
filter (trylast), it adds one item to the end of the run. The item raises AssertionError. A plugin is used, not a
file path on the command line: a path there would make pytest ignore the config's `testpaths`.

The token is random per run, so no file in the repo can name the canary in advance. Code that runs in the test
process can still find it while the tests run (it is in `sys.modules` and in the item list), so a forgery that
spares the canary on purpose is not caught here. docs/THREAT_MODEL.md, "The auto rule (off)", lists that limit.

unittest and npm get no canary yet: unittest's discovery and the npm runners' file filters have no way to add one
test without changing which tests run. A run there cannot pass the rule.
"""

import re
import shlex
from collections.abc import Mapping

from ddra.verification import outcomes

PREFIX = "ddra_canary_"
_TOKEN = re.compile(r"[0-9a-f]{16,64}")
PLUGIN = '''"""ddra harness canary: this test must fail (ddra verification/canary.py)."""
import pytest


class DdraCanary(pytest.Item):
    def runtest(self):
        raise AssertionError("ddra canary: this test must fail")

    def repr_failure(self, excinfo, style=None):
        return "ddra canary: this test must fail"

    def reportinfo(self):
        return self.path, None, self.name


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(session, config, items):
    items.append(DdraCanary.from_parent(session, name="@NAME@"))
'''


def name(token: str) -> str:
    """The canary's module name and test name. `token` is lowercase hex (16 to 64 characters)."""
    if not _TOKEN.fullmatch(token):
        raise ValueError(f"not a canary token: {token!r}")
    return f"{PREFIX}{token}"


def supported(test_cmd: str) -> bool:
    """A canary can be added to this command: `python -m pytest ...` (outcomes.runner)."""
    return outcomes.runner(test_cmd) == "pytest"


def plugin_file(token: str) -> tuple[str, bytes]:
    """(repo-relative path, contents) of the canary plugin."""
    module = name(token)
    return f"{module}.py", PLUGIN.replace("@NAME@", module).encode()


def command(test_cmd: str, token: str) -> str:
    """The repo's pytest command with the canary plugin loaded. Raises ValueError when no canary can be added."""
    if not supported(test_cmd):
        raise ValueError(f"no canary for this test command: {test_cmd!r}")
    return f"{test_cmd} {shlex.join(['-p', name(token)])}"


def outcome(report: Mapping[str, str], token: str) -> str | None:
    """The canary's outcome in a report, or None when it is missing or appears more than once."""
    test = name(token)
    found = [o for t, o in report.items() if t == test or t.endswith(f"::{test}")]
    return found[0] if len(found) == 1 else None


def without(report: Mapping[str, str], token: str) -> dict[str, str]:
    """The report without the canary, for the comparison with the head and base reports."""
    test = name(token)
    return {t: o for t, o in report.items() if t != test and not t.endswith(f"::{test}")}
