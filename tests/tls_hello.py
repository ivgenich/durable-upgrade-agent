"""A real TLS ClientHello from Python's own ssl module, as an npm or pip client would send it through the proxy."""

import contextlib
import ssl


def client_hello(server_name: str | None) -> bytes:
    """The bytes a TLS client writes first; `server_name=None` sends no SNI extension."""
    ctx = ssl.create_default_context()
    if server_name is None:
        ctx.check_hostname = False
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    conn = ctx.wrap_bio(incoming, outgoing, server_hostname=server_name)
    with contextlib.suppress(ssl.SSLWantReadError):
        conn.do_handshake()
    return outgoing.read()
