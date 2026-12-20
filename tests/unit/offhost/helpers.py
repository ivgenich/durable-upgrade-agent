"""Shared stand-ins: a key file, a folder-backed destination, and settings that turn the copy on."""

import shutil
from pathlib import Path

from ddra.core.config import Settings

KEY_HEX = "11" * 32
NO_FILES = (Path(__file__).parent / "does-not-exist.env",)


def key_file(tmp: Path, text: str = KEY_HEX, mode: int = 0o600) -> Path:
    path = tmp / "copy.key"
    path.write_text(text + "\n")
    path.chmod(mode)
    return path


def settings(**values: object) -> Settings:
    return Settings(_env_file=NO_FILES, **values)  # type: ignore[call-arg,arg-type]


class FolderDest:
    """put/get against a folder; `corrupt` changes what get returns, `fail_put` refuses the upload."""

    def __init__(self, root: Path, *, corrupt: bool = False, fail_put: bool = False) -> None:
        self.root, self.corrupt, self.fail_put = root, corrupt, fail_put
        root.mkdir(parents=True, exist_ok=True)

    def put(self, local: Path, name: str) -> None:
        from ddra.offhost.transport import CopyError

        if self.fail_put:
            raise CopyError("copy command cp failed (exit 1); run it by hand to see why")
        shutil.copyfile(local, self.root / name)

    def get(self, name: str, local: Path, *, max_bytes: int, what: str = "download") -> None:
        shutil.copyfile(self.root / name, local)
        if self.corrupt:
            with local.open("ab") as f:
                f.write(b"x")

    def describe(self) -> str:
        return "folder"
