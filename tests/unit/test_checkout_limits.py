import io
import tarfile
from pathlib import Path

import pytest

from ddra.github.checkout import CheckoutError, extract


def _tar(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_unpacked_size_is_capped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ddra.github.checkout.MAX_UNPACKED_BYTES", 1000)
    archive = _tar({f"o-r-abc/f{i}.js": b"0" * 600 for i in range(2)})  # compresses to almost nothing
    assert len(archive) < 1000
    with pytest.raises(CheckoutError, match="unpacks"):
        extract(archive, tmp_path / "t")
    assert not (tmp_path / "t").exists()


@pytest.mark.parametrize(
    "names",
    [
        ["o-r-abc/src/index.js", "o-r-abc/src/INDEX.js"],
        ["o-r-abc/Src/a.js", "o-r-abc/src/b.js"],  # parent directories collide too
        ["o-r-abc/café.js", "o-r-abc/café.js"],  # same name, NFC vs NFD
    ],
)
def test_case_colliding_paths_are_refused(tmp_path: Path, names: list[str]) -> None:
    with pytest.raises(CheckoutError, match="case"):
        extract(_tar(dict.fromkeys(names, b"x")), tmp_path / "t")
    assert not (tmp_path / "t").exists()


def test_distinct_paths_are_fine(tmp_path: Path) -> None:
    assert extract(_tar({"o-r-abc/src/a.js": b"1", "o-r-abc/src/b.js": b"2"}), tmp_path / "t") == 2
