import pytest

import fetchkit
from fetchkit.errors import HTTPError
from profiles.lookup import find_profile


def test_a_server_error_still_raises(monkeypatch):
    def server_error(url):
        raise HTTPError(500, url)

    monkeypatch.setattr(fetchkit, "get", server_error)
    with pytest.raises(HTTPError):
        find_profile("ada")
