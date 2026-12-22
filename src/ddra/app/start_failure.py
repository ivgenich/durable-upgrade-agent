"""A start-up that fails for a reason the operator can fix is logged as one line (console/errors.py), not a traceback.

Starlette sends the traceback as the text of the `lifespan.startup.failed` message, and uvicorn logs that text. This
middleware changes the text only: the exception goes on, and uvicorn still exits with code 3.
"""

import sys

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ddra.console.errors import explain


class PlainStartFailure:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def plain(message: Message) -> None:
            # Starlette sends this inside its `except`, so the exception being handled is the reason.
            if message["type"] == "lifespan.startup.failed" and (line := explain(sys.exception())) is not None:
                message = {**message, "message": f"ddra-serve: {line}"}
            await send(message)

        await self._app(scope, receive, plain if scope["type"] == "lifespan" else send)
