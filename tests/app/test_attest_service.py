"""ddra-serve and DDRA_ATTEST_KEY_PATH: off by default, and on it signs a pushed run by itself."""

import json
import time
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ddra.app import attest_loop
from ddra.app.main import create_app
from ddra.attest import keys, records, verify
from ddra.core.config import Settings
from ddra.storage.db import Conn
from tests.app.test_service import StubEngine
from tests.attest_seed import REPO, seed_push
from tests.helpers import db_url

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("on", [False, True])
def test_the_service_signs_only_with_a_key(
    conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, on: bool
) -> None:
    monkeypatch.setattr(attest_loop.AttestLoop.__init__, "__defaults__", (0.05,))
    key = keys.generate(tmp_path / "k.pem")
    run_id = seed_push(conn)
    cfg = Settings(
        database_url=db_url(conn),
        webhook_secret=SecretStr("whsec"),
        repos=REPO,
        webhook_catch_up_s=0,
        attest_key_path=tmp_path / "k.pem" if on else None,
    )
    found: list[dict[str, Any]] = []
    with TestClient(create_app(cfg, engine=StubEngine(), drain_interval_s=60.0, sweeper=lambda _conn: None)):
        deadline = time.monotonic() + (10.0 if on else 1.0)
        while not found and time.monotonic() < deadline:
            found = records.envelopes(conn, run_id)
            conn.commit()
            time.sleep(0.02)
    assert len(found) == int(on)
    if on:
        public: Any = load_pem_public_key(key.public_pem().encode())
        assert verify.check(json.dumps(found[0]).encode(), {key.key_id: public}).good
