"""Token for the spike's GitHub calls. Taken from the gh CLI at call time; never printed or stored."""

import subprocess


def gh_token() -> str:
    return subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True).stdout.strip()
