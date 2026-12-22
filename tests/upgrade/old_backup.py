"""Run with a release's own code: its backup and restore (ddra.mac.backup), with pg_dump and pg_restore from the
Postgres container, as tests/integration/test_offhost_e2e.py runs them.

    python old_backup.py backup <database_url> <folder> <container>     prints the dump's path
    python old_backup.py restore <new_database_url> <dump> <container>
"""

import sys
from pathlib import Path

from ddra.mac import backup


def main() -> None:
    command, url, path, container = sys.argv[1:5]
    tools = backup.Tools(prefix=("docker", "exec", "-i", "-e", "PGPASSWORD", container), host="127.0.0.1:5432")
    if command == "backup":
        print(backup.backup(url, Path(path), tools=tools))
    else:
        backup.restore(Path(path), url, tools=tools)


if __name__ == "__main__":
    main()
