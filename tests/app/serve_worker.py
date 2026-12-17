"""One ddra-serve process with a stub engine, for the single-instance test: the real app factory, start-up, lock and
HTTP server under uvicorn, no DBOS, no GitHub, no Docker.

DDRA_WORKER_DATABASE_URL=... python -m tests.app.serve_worker <port>
"""

import os
import sys

import uvicorn

from ddra.app.main import create_app
from ddra.core.config import Settings
from tests.app.test_service import StubEngine


def main() -> None:
    port = int(sys.argv[1])
    settings = Settings(  # no env files: the operator's own ~/.config/ddra settings stay out of the test
        _env_file=None,  # type: ignore[call-arg]
        database_url=os.environ["DDRA_WORKER_DATABASE_URL"],
        webhook_catch_up_s=0,
    )
    app = create_app(settings, engine=StubEngine(), sweeper=lambda _conn: None)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()
