"""A rotating log file for the service under launchd (`ddra-serve --log-file`): 10 MB per file, 5 old files kept.

launchd does not rotate StandardOutPath, so the service writes its own log through RotatingFileHandler, for its
own loggers and uvicorn's alike.

Everywhere else (systemd, compose, a terminal) the lines go to stderr. uvicorn sets up only its own loggers, and Python
drops the INFO lines of a logger nobody set up, so console_config adds ddra's.
"""

import copy
from pathlib import Path
from typing import Any

from uvicorn.config import LOGGING_CONFIG

MAX_BYTES = 10 * 1024 * 1024
BACKUPS = 5
FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def console_config() -> dict[str, Any]:
    """uvicorn's own config, plus ddra's lines from INFO up, to stderr."""
    config = copy.deepcopy(LOGGING_CONFIG)
    config["loggers"]["ddra"] = {"handlers": ["default"], "level": "INFO", "propagate": False}
    return config


def rotating_config(path: Path, *, level: str = "INFO") -> dict[str, Any]:
    """A logging.config.dictConfig for uvicorn's `log_config`: every logger to one rotating file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = {
        "class": "logging.handlers.RotatingFileHandler",
        "filename": str(path),
        "maxBytes": MAX_BYTES,
        "backupCount": BACKUPS,
        "encoding": "utf-8",
        "formatter": "plain",
    }
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"plain": {"format": FORMAT}},
        "handlers": {"file": handler},
        "root": {"handlers": ["file"], "level": level},
        "loggers": {
            name: {"handlers": ["file"], "level": level, "propagate": False}
            for name in ("uvicorn", "uvicorn.error", "uvicorn.access")
        },
    }
