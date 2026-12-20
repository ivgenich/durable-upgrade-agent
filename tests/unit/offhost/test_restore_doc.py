"""The Linux restore from an off-host copy (docs/RUNBOOK.md) runs the tool as the backup unit does: the root-only
settings file read by systemd, no env files of its own, as the ddra user."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _linux_blocks() -> list[str]:
    text = (ROOT / "docs/RUNBOOK.md").read_text()
    section = text.split("## Restore from an off-host copy", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"```sh\n(.*?)```", section, re.DOTALL)
    return [b for b in blocks if "systemd-run" in b]


def test_the_linux_fetch_and_open_read_the_backup_copy_settings() -> None:
    unit = (ROOT / "deploy/linux/systemd/ddra-backup.service").read_text()
    assert "EnvironmentFile=-/etc/ddra/backup-copy.env" in unit
    assert "Environment=DDRA_ENV_FILES=none" in unit
    blocks = _linux_blocks()
    assert [b for b in blocks if " fetch " in b]
    assert [b for b in blocks if " open " in b]
    for block in blocks:
        assert "-p EnvironmentFile=/etc/ddra/backup-copy.env" in block
        assert "-p Environment=DDRA_ENV_FILES=none" in block
        assert "-p User=ddra" in block
        assert "/opt/ddra/.venv/bin/ddra-offhost" in block
