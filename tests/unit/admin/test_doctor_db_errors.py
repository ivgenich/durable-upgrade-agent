"""A database error never shows the URL's password, in the text output or in --json."""

import io
import json

import psycopg
import pytest

from ddra.admin.doctor import run
from ddra.admin.doctor.db_read import UNUSABLE, one_line
from ddra.core.repo_settings import RepoPolicy
from tests.unit.admin.doctor_fakes import FakeGitHub, settings

BAD_URL = "postgresql://postgres:s3cretPW%zz@127.0.0.1:1/x"  # psycopg quotes the password back in its error
# Passwords holding #, ? or /: urlsplit cuts them short, libpq takes all up to the last @ (and quotes a piece).
SPLIT_URLS = {
    "postgresql://u:ab#c%zzQ@127.0.0.1:1/db": ("ab#c%zzQ", "ab#c", "c%zzQ"),
    "postgresql://u:Sec?ret%9@127.0.0.1:1/db": ("Sec?ret%9", "ret%9"),
    "postgresql://u:abc%zz/def9@127.0.0.1:1/db": ("abc%zz/def9", "abc%zz", "def9"),
}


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


@pytest.mark.parametrize("url", sorted(SPLIT_URLS))
def test_psycopg_quotes_split_passwords(url: str) -> None:
    with pytest.raises(psycopg.Error) as caught:
        psycopg.connect(url, connect_timeout=1)
    quoted = str(caught.value)
    assert any(piece in quoted for piece in SPLIT_URLS[url])  # the leak is real
    text = one_line(caught.value, url)
    assert not any(piece in text for piece in SPLIT_URLS[url])


@pytest.mark.parametrize("as_json", [False, True])
@pytest.mark.parametrize("url", sorted(SPLIT_URLS))
def test_split_passwords_are_not_printed(url: str, as_json: bool) -> None:
    out = io.StringIO()
    run.main(
        "acme/widget",
        as_json_output=as_json,
        settings=settings(database_url=url),
        out=out,
        reader=lambda _s: FakeGitHub(),
        policy=lambda s: (RepoPolicy.from_repo_list(s.repo_list, s.push_policy), ""),
    )
    text = out.getvalue()
    for piece in SPLIT_URLS[url]:
        assert piece not in text
        assert json.dumps(piece)[1:-1] not in text


def test_any_four_characters_left_withhold_the_message() -> None:
    """The last check: a piece the forms missed (here a reversed quote) still withholds the message."""
    url = "postgresql://u:wxyz1234@h/d"
    assert one_line(ValueError("token 1234wxyz"), url) == UNUSABLE
