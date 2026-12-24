"""An operator's mistake or an outage as one plain line, for the console scripts. Anything else keeps its traceback.

The line is our own. pydantic's text holds the value it refused, and a database error can hold parts of the URL, so
neither is ever printed (settings_error.line leaves the value out). GitHub's errors are our client's text: the method,
the path, the status and GitHub's message.
"""

import sys
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from jwt.exceptions import InvalidKeyError
from pydantic import ValidationError

from ddra.app.instance_lock import InstanceLockHeldError
from ddra.attest.keys import AttestKeyError
from ddra.core import settings_error
from ddra.core.config import MissingSettingsError, Settings
from ddra.core.keychain import KeychainError
from ddra.core.repo_settings_file import RepoSettingsError
from ddra.core.secret_files import SecretFileError
from ddra.core.setting_names import UnknownSettingError
from ddra.github.errors import GitHubError, RateLimitedError, UnclearResponseError
from ddra.mac.backup import BackupError
from ddra.pricing.start_check import ModelNotPricedError
from ddra.sandbox.docker_endpoint import DockerEndpointError
from ddra.sandbox.runtime_check import SandboxRuntimeError
from ddra.storage.db_errors import is_connection_loss
from ddra.storage.migrate import MigrationError
from ddra.storage.schema_adopt import AdoptionError
from ddra.workflows.app_owner import OldLiveRunningError

FAILED = 1
MAX_CHARS = 500
# Raised with a text of our own that names what to change.
OWN_WORDS = (
    MissingSettingsError,
    UnknownSettingError,
    ModelNotPricedError,
    RepoSettingsError,
    SecretFileError,
    AttestKeyError,
    KeychainError,
    DockerEndpointError,
    SandboxRuntimeError,
    InstanceLockHeldError,
    MigrationError,
    AdoptionError,
    BackupError,
    OldLiveRunningError,
)
URL = "the database URL (DDRA_DATABASE_URL)"
# What Postgres or psycopg says while connecting, lower case -> what we say. Matched in this order.
REFUSED = {
    "authentication failed": f"Postgres refused the user or the password in {URL}",
    "no password supplied": f"Postgres asks for a password and {URL} has none",
    "does not exist": f"the database or the user in {URL} does not exist",
    "permission denied": f"the user in {URL} may not connect to that database",
    "no pg_hba.conf entry": f"Postgres does not let this host or user in (pg_hba.conf); check {URL}",
    # In the compose stack the name `postgres` exists only while that container runs.
    "failed to resolve host": (
        f"the host name in {URL} cannot be resolved: check the name, and if Postgres runs in a container"
        " on the same Docker network, that the container is running"
    ),
    "no such file or directory": f"there is no Postgres socket at the path in {URL}",
    "connection info string": f"{URL} cannot be read: it must look like postgresql://user:password@host:5432/name",
    "connection option": f"{URL} has an option or a port that cannot be used",
    "invalid uri": f"{URL} cannot be read: it must look like postgresql://user:password@host:5432/name",
    # libpq's text for a space also says "percent-encoded", so it is matched before that one
    "unexpected spaces": f"{URL} cannot be read: a space in the password must be written %20",
    "percent-encoded": f"{URL} cannot be read: a % in the password must be written %25",
}


def explain(exc: BaseException | None) -> str | None:
    """One line for an error an operator can act on; None for any other."""
    if isinstance(exc, ValidationError):
        return f"bad setting: {settings_error.line(exc)}" if exc.title == Settings.__name__ else None
    if isinstance(exc, OWN_WORDS):
        return _one_line(str(exc))
    if isinstance(exc, InvalidKeyError):
        return "the GitHub App's private key cannot be read. Check the file at DDRA_GITHUB_PRIVATE_KEY_PATH"
    if isinstance(exc, psycopg.Error):
        return _database(exc)
    if isinstance(exc, GitHubError):
        return _github(exc)
    return None


def _database(exc: psycopg.Error) -> str | None:
    if is_connection_loss(exc):
        return f"cannot reach Postgres, or it dropped the connection ({type(exc).__name__}). Is it running at {URL}?"
    if exc.sqlstate is not None and exc.sqlstate[:2] not in ("28", "3D"):
        return None  # a statement failed: not a matter of the URL
    text = str(exc).lower()
    known = next((said for phrase, said in REFUSED.items() if phrase in text), None)
    # Some of these texts hold the whole URL, password included, so an unknown one must not be left to a traceback.
    return known or (f"{URL} cannot be used: a part of it is not valid" if _while_connecting(exc) else None)


def _while_connecting(exc: psycopg.Error) -> bool:
    """Raised inside psycopg's own connect: about the URL or the server, never about a statement of ours."""
    frames = traceback.walk_tb(exc.__traceback__)
    package = Path(psycopg.__file__).parent
    return any(f.f_code.co_name == "connect" and package in Path(f.f_code.co_filename).parents for f, _ in frames)


def _github(exc: GitHubError) -> str:
    said = _one_line(str(exc))
    if isinstance(exc, RateLimitedError):
        return f"GitHub: {said}"
    if isinstance(exc, UnclearResponseError):
        return f"GitHub gave no usable answer: {said}. Check the network and DDRA_GITHUB_API_URL, then try again"
    if "HTTP 401" in said:
        return f"GitHub refused the App's credentials: {said}. Check DDRA_GITHUB_APP_ID and the App's private key"
    if "HTTP 404" in said:
        return f"GitHub did not find it: {said}. Check the name, and that the App is installed on the repo"
    return f"GitHub refused the request: {said}"


def _one_line(text: str) -> str:
    return " ".join(text.split())[:MAX_CHARS]


@contextmanager
def plain_errors(prog: str) -> Iterator[None]:
    """Around a command (also as a decorator of its main): an explained error is printed to stderr, and the exit is 1,
    the code a traceback gave."""
    try:
        yield
    except Exception as exc:
        line = explain(exc)
        if line is None:
            raise
        print(f"{prog}: {line}", file=sys.stderr)
        raise SystemExit(FAILED) from None
