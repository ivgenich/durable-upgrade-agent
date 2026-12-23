"""Operator mistakes as one line (console/errors.py): it names the setting, never shows a value, and leaves every other
error its traceback."""

from collections.abc import Callable
from pathlib import Path

import psycopg
import pytest
from jwt.exceptions import InvalidKeyError
from pydantic import BaseModel

from ddra.admin import cli as admin_cli
from ddra.app import serve
from ddra.app.main import create_app
from ddra.console.errors import explain, plain_errors
from ddra.core.config import Settings
from ddra.github.errors import RateLimitedError, RequestRejectedError, UnclearResponseError
from ddra.live import run_pr
from ddra.mac import cli as mac_cli

SECRET = "s3cr3tpw"  # must never be printed
UNSPLITTABLE = f"postgresql://ddra:{SECRET}\u2100x@127.0.0.1:1/x"  # urlsplit refuses U+2100 in it


@pytest.fixture(autouse=True)
def _no_real_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DDRA_ENV_FILES", "none")
    monkeypatch.setenv("HOME", str(tmp_path))


Run = Callable[[], object]
COMMANDS: dict[str, Run] = {
    "ddra-serve": lambda: serve.main([], run=lambda *_a, **_k: Settings()),
    "ddra-live": lambda: run_pr.main(["acme/widget", "1"]),
    "ddra-admin": lambda: admin_cli.main(["migrate"]),
}


@pytest.mark.parametrize("prog", sorted(COMMANDS))
def test_a_bad_setting_is_one_line(
    prog: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DDRA_MAX_LLM_CALLS", SECRET)
    with pytest.raises(SystemExit) as exit_:
        COMMANDS[prog]()
    assert exit_.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith(f"{prog}: bad setting: DDRA_MAX_LLM_CALLS: ")
    assert err.count("\n") == 1
    assert SECRET not in err


@pytest.mark.parametrize(
    ("url", "said"),
    [
        (f"nonsense {SECRET}", "must look like postgresql://"),
        (f"postgresql://u:{SECRET}%zz@127.0.0.1/x", "%25"),
        (f"postgresql://u:{SECRET}@127.0.0.1/x?{SECRET}=1", "must look like postgresql://"),
        (f"postgresql://u:{SECRET}@/x?host=/nowhere", "socket"),
        (f"postgresql://u:{SECRET} x@127.0.0.1/x", "a space in the password must be written %20"),
        (f"postgresql://u:{SECRET}@no-such-host.invalid/x", "cannot be resolved"),
        (f"postgresql://u:{SECRET}@no-such-host.invalid/x", "that the container is running"),
        (f"postgresql://u:{SECRET}@127.0.0.1:1/x", ""),
        (f"postgresql://u:{SECRET}@[::1/x", "not valid"),
        (f"postgresql://u:{SECRET}@[]/x", "not valid"),
        (f"postgresql://u:{SECRET}@[::1]x/x", "not valid"),
        (f"postgresql://u:{SECRET}@127.0.0.1/x?sslmode", "not valid"),
        (f"postgresql://u:{SECRET}@127.0.0.1:1/x?sslmode={SECRET}", "not valid"),
    ],
)
def test_a_database_url_that_does_not_work_names_the_setting(
    url: str, said: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(psycopg.Error) as failed:
        psycopg.connect(url, connect_timeout=3)
    line = explain(failed.value)
    assert line is not None
    assert "DDRA_DATABASE_URL" in line
    assert said in line
    assert admin_cli.main(["--database-url", url, "migrate"]) == 1
    printed = capsys.readouterr()
    assert SECRET not in line + printed.out + printed.err


@pytest.mark.parametrize(
    ("exc", "said"),
    [
        (UnclearResponseError("GET /repos/o/r: ConnectError"), "DDRA_GITHUB_API_URL"),
        (RequestRejectedError("GET /repos/o/r: HTTP 401 Bad credentials"), "DDRA_GITHUB_APP_ID"),
        (RequestRejectedError("GET /repos/o/r: HTTP 404 Not Found"), "installed on the repo"),
        (RequestRejectedError("GET /repos/o/r: HTTP 422 no"), "HTTP 422"),
        (RateLimitedError(60.0), "60"),
        (InvalidKeyError(SECRET), "DDRA_GITHUB_PRIVATE_KEY_PATH"),
    ],
)
def test_github_errors_say_what_to_check(exc: Exception, said: str) -> None:
    line = explain(exc)
    assert line is not None
    assert said in line
    assert SECRET not in line
    assert "\n" not in line


class _Other(BaseModel):
    n: int


@pytest.mark.parametrize(
    "exc",
    [ValueError("a bug"), RuntimeError("a bug"), psycopg.errors.UndefinedTable("no table"), psycopg.DataError("x")],
)
def test_any_other_error_keeps_its_traceback(exc: Exception) -> None:
    assert explain(exc) is None
    with pytest.raises(type(exc)), plain_errors("ddra-x"):
        raise exc


def test_a_model_that_is_not_the_settings_is_a_bug() -> None:
    with pytest.raises(ValueError, match="1 validation error"), plain_errors("ddra-x"):
        _Other(n="x")  # type: ignore[arg-type]


def test_missing_settings_are_named(capsys: pytest.CaptureFixture[str]) -> None:
    def factory(*_args: object, **_kwargs: object) -> None:
        create_app()  # as uvicorn calls the factory

    with pytest.raises(SystemExit) as exit_:
        serve.main([], run=factory)
    assert exit_.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("ddra-serve: missing settings: DDRA_GITHUB_APP_ID, ")
    assert err.count("\n") == 1


@pytest.mark.parametrize("command", [["backup"], ["restore", "x.dump", "--to", UNSPLITTABLE]])
def test_a_url_python_cannot_split_is_not_quoted_back(
    command: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """U+2100 in the password: urlsplit's own error holds the user, the password and the host."""
    monkeypatch.setenv("DDRA_DATABASE_URL", UNSPLITTABLE)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.dump").write_bytes(b"x")
    with pytest.raises(SystemExit) as exit_:
        mac_cli.main(command)
    assert exit_.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("ddra-mac: the database URL (DDRA_DATABASE_URL, or the one on the command line) cannot")
    assert SECRET not in err
