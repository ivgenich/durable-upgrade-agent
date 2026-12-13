"""Where the service and the bench keep local working files (snapshots, run output).

DDRA_WORK_DIR overrides the default `./.cache`, so an installed package never writes inside site-packages.
Read straight from the environment for now; it belongs in Settings as `work_dir`.
"""

import os
from pathlib import Path

WORK_DIR_ENV = "DDRA_WORK_DIR"
DEFAULT_WORK_DIR = Path(".cache")


def work_dir(*parts: str) -> Path:
    """The work directory (DDRA_WORK_DIR or ./.cache), joined with `parts`. Not created here."""
    base = os.environ.get(WORK_DIR_ENV) or DEFAULT_WORK_DIR
    return Path(base).expanduser().joinpath(*parts)
