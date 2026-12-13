import stat
import threading
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path

import pytest

from ddra.live import setup_app
from ddra.live.setup_app import save_key, secure_dir, write_private


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_existing_config_dir_is_tightened(tmp_path: Path) -> None:
    cfg = tmp_path / "ddra"
    cfg.mkdir(mode=0o755)
    cfg.chmod(0o755)
    secure_dir(cfg)
    assert _mode(cfg) == 0o700


def test_app_json_is_written_0600_even_over_a_loose_file(tmp_path: Path) -> None:
    target = tmp_path / "app.json"
    target.write_text("old")
    target.chmod(0o644)
    write_private(target, "{}", exclusive=False)
    assert target.read_text() == "{}"
    assert _mode(target) == 0o600


def test_key_is_saved_as_app_pem(tmp_path: Path) -> None:
    path, installed = save_key(tmp_path, "KEY")
    assert (path, installed) == (tmp_path / "app.pem", True)
    assert path.read_text() == "KEY"
    assert _mode(path) == 0o600
    assert not (tmp_path / "app.pem.new").exists()


def test_key_appearing_meanwhile_is_never_overwritten(tmp_path: Path) -> None:
    (tmp_path / "app.pem").write_text("EXISTING")
    (tmp_path / "app.pem.new").write_text("LEFTOVER")
    path, installed = save_key(tmp_path, "NEW")
    assert not installed
    assert (tmp_path / "app.pem").read_text() == "EXISTING"
    assert (tmp_path / "app.pem.new").read_text() == "LEFTOVER"
    assert path == tmp_path / "app.pem.new-1"
    assert path.read_text() == "NEW"
    assert _mode(path) == 0o600


def _get(port: int, host: str) -> int:
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", "/", headers={"Host": host})
    status = conn.getresponse().status
    conn.close()
    return status


def test_server_answers_only_its_own_host_header() -> None:
    server = HTTPServer(("127.0.0.1", 0), setup_app._Handler)
    port = server.server_address[1]
    setup_app._Handler.host = f"127.0.0.1:{port}"
    setup_app._Handler.page = b"page"
    try:
        for host, expected in [(f"evil.example:{port}", 421), (f"localhost:{port}", 421), (f"127.0.0.1:{port}", 200)]:
            t = threading.Thread(target=server.handle_request)
            t.start()
            assert _get(port, host) == expected
            t.join(5)
    finally:
        server.server_close()


def test_main_refuses_before_opening_the_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mp = monkeypatch
    (tmp_path / "app.pem").write_text("x")
    opened: list[str] = []
    mp.setattr(setup_app, "CONFIG_DIR", tmp_path)
    mp.setattr("webbrowser.open", opened.append)
    with pytest.raises(SystemExit):
        setup_app.main(["o/r", "--port", "0"])
    assert opened == []
    assert (tmp_path / "app.pem").read_text() == "x"
