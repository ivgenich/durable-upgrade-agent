"""`ddra-admin runs retry`'s output when something goes wrong: a database the code cannot use is a line, not a
traceback, and every line is printed as it is made, so an error part-way still shows the runs already made."""

import contextlib
import functools
import io
from typing import Any

import psycopg
import pytest

from ddra.admin import cli, retry_select, runs_cli, runs_retry
from ddra.core.config import Settings
from ddra.storage.migrate import ChangedMigrationError, DatabaseNewerError
from tests.unit.test_runs_retry_cli import REPO, _run

SETTINGS = Settings(  # type: ignore[call-arg]
    _env_file=None, database_url="postgresql://nowhere/none", repos=REPO, budget_usd_per_day=5
)


def _main(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> tuple[int, str]:
    monkeypatch.setattr(runs_cli, "connect", lambda url: contextlib.nullcontext(_NoDb()))
    fake_app = functools.partial(runs_cli.command, app=lambda cfg: (None, lambda repo: 1, "bot"))
    monkeypatch.setattr(runs_cli, "command", fake_app)
    out = io.StringIO()
    code = cli.main(argv, settings=lambda: SETTINGS, out=out)
    return code, out.getvalue()


class _NoDb:
    def commit(self) -> None:
        pass


@pytest.mark.parametrize("error", [DatabaseNewerError("the database has 0009"), ChangedMigrationError("0002 changed")])
def test_a_database_this_code_cannot_use_is_a_line(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def check(conn: Any) -> list[int]:
        raise error

    monkeypatch.setattr(runs_cli, "check", check)
    code, text = _main(monkeypatch, ["runs", "retry"])
    assert code == 1
    assert text == f"ddra-admin: {error}\n"


def test_runs_made_before_a_database_error_are_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runs_cli, "check", lambda conn: [])
    monkeypatch.setattr(retry_select, "candidates", lambda conn, **kw: [_run(run_id="r1"), _run(run_id="r2")])
    made: list[str] = []

    def one(conn: Any, service: Any, c: Any, run: Any) -> runs_retry.Line:
        if made:
            raise psycopg.OperationalError("server closed the connection")
        made.append(c.run_id)
        return runs_retry.Line(c.run_id, "FAILED docker_unavailable", new_run="new1", head="h1")

    monkeypatch.setattr(runs_retry, "_one", one)
    code, text = _main(monkeypatch, ["runs", "retry", "--yes"])
    assert code == 1
    assert "retry  r1  FAILED docker_unavailable: new run new1 for head h1, waiting\n" in text
    assert text.index("new run new1") < text.index("database error")


def test_the_crash_loop_warning_comes_before_any_run_is_made(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runs_cli, "check", lambda conn: [])
    monkeypatch.setattr(retry_select, "candidates", lambda conn, **kw: [_run(run_id="r1")])
    out_at_first_run: list[str] = []
    out = io.StringIO()

    def one(conn: Any, service: Any, c: Any, run: Any) -> runs_retry.Line:
        out_at_first_run.append(out.getvalue())
        return runs_retry.Line(c.run_id, "FAILED docker_unavailable", new_run="new1", head="h1")

    monkeypatch.setattr(runs_cli, "connect", lambda url: contextlib.nullcontext(_NoDb()))
    monkeypatch.setattr(runs_retry, "_one", one)
    args = cli._parser().parse_args(["runs", "retry", "--yes", "--include-crashed"])
    code = runs_cli.command(args, lambda: SETTINGS, out.write, None, app=lambda cfg: (None, lambda r: 1, "bot"))
    assert code == 0
    assert out_at_first_run[0].startswith("WARNING: --include-crashed")
