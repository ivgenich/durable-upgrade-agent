"""ddra-serve without --log-file (systemd, compose) prints ddra's own INFO lines, each once, to stderr."""

import subprocess
import sys

PROGRAM = """
import logging, logging.config
from ddra.app.logs import console_config
logging.config.dictConfig(console_config())
logging.getLogger("ddra.app.attest_loop").info("approval records are signed with the key k")
logging.getLogger("ddra.app.drainer").warning("a warning")
logging.getLogger("httpx").info("HTTP Request: GET https://api.github.com/x")
"""


def test_info_lines_of_ddra_are_shown_and_other_libraries_stay_quiet() -> None:
    done = subprocess.run([sys.executable, "-c", PROGRAM], capture_output=True, text=True, timeout=60, check=True)
    lines = done.stderr.splitlines()
    assert [line.split()[0] for line in lines] == ["INFO:", "WARNING:"]
    assert lines[0].endswith("approval records are signed with the key k")
    assert done.stdout == ""
