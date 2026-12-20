"""A database error never shows the URL's password, in the text output or in --json."""

import io

import psycopg
import pytest

from ddra.admin.doctor import run
from ddra.admin.doctor.db_read import UNUSABLE, one_line
from ddra.core.repo_settings import RepoPolicy
from tests.unit.admin.doctor_fakes import FakeGitHub, settings

BAD_URL = "postgresql://postgres:s3cretPW%zz@127.0.0.1:1/x"  # psycopg quotes the password back in its error


@pytest.mark.parametrize("as_json", [False, True])
def test_bad_url_password_is_not_printed(as_json: bool) -> None:
    out = io.StringIO()
    run.main(
        "acme/widget",
        as_json_output=as_json,
        settings=settings(database_url=BAD_URL),
        out=out,
        reader=lambda _s: FakeGitHub(),
        policy=lambda s: (RepoPolicy.from_repo_list(s.repo_list, s.push_policy), ""),
    )  # the real open_db: psycopg itself refuses the URL
    text = out.getvalue()
    assert "s3cretPW" not in text
    assert "invalid percent-encoded token" in text  # the cause is still said


def test_psycopg_really_quotes_the_password() -> None:
    """The leak this guards against: if psycopg stops quoting it, this test says the guard is untested."""
    with pytest.raises(psycopg.Error) as caught:
        psycopg.connect(BAD_URL, connect_timeout=1)
    assert "s3cretPW" in str(caught.value)
    assert "s3cretPW" not in one_line(caught.value, BAD_URL)


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("postgresql://u:p%41ssword@h/d", 'bad "pAssword" here'),  # percent-decoded form
        ("postgresql://u:p%41ssword@h/d", 'bad "p%41ssword" here'),  # as written
        ("host=h password=hunter22 user=u", "x password=hunter22 y"),  # key=value form
        ("host=h password='hunter 22' user=u", "bad 'hunter 22'"),
        ("postgresql://u:pw0rd123@h/d", "from postgresql://u:other@h/d"),  # any user:...@ left
    ],
)
def test_every_form_is_removed(url: str, message: str) -> None:
    text = one_line(ValueError(message), url)
    for secret in ("pAssword", "p%41ssword", "hunter22", "hunter 22", "other"):
        assert secret not in text


def test_short_password_withholds_the_message() -> None:
    assert one_line(ValueError("token: ab"), "postgresql://u:ab@h/d") == UNUSABLE


def test_no_password_keeps_the_message() -> None:
    assert one_line(ValueError("relation x does not exist"), "postgresql://u@h/d") == "relation x does not exist"
