"""Hardened `docker run` argv and volume handling. The Docker socket is never given to a container."""

import subprocess
from pathlib import Path

SANDBOX_UID = "10001:10001"
LABEL = "ddra.spike=1"
COPY_IMAGE = "alpine:3.23@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2"  # by digest
# The volume is mounted one level above the repo so tests that write to ../ still work
# while the image's root filesystem stays read-only.
VOLUME_MOUNT = "/sandbox"
REPO_DIR = "/sandbox/repo"


def hardened_run(*, name: str, volume: str, image: str, network: str, script: str, timeout_s: int) -> list[str]:
    return [
        "docker", "run", "--rm", "--name", name, "--label", LABEL,
        "--user", SANDBOX_UID,
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--read-only",
        "--tmpfs", "/tmp:rw,size=768m,mode=1777",
        "--pids-limit", "512", "--memory", "3g", "--cpus", "2",
        "--network", network,
        "-e", "HOME=/tmp", "-e", "npm_config_cache=/tmp/.npm", "-e", "CI=1",
        "-v", f"{volume}:{VOLUME_MOUNT}", "-w", REPO_DIR,
        image, "timeout", "-s", "KILL", str(timeout_s), "sh", "-c", script,
    ]


def run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, check=False)


def fresh_volume(volume: str, tree: Path) -> None:
    """Recreate the volume and copy the tree in (without .git), owned by the sandbox user."""
    run(["docker", "volume", "rm", "-f", volume])
    subprocess.run(["docker", "volume", "create", "--label", LABEL, volume], check=True, capture_output=True)
    tar = subprocess.Popen(["tar", "-C", str(tree), "--exclude", ".git", "-cf", "-", "."], stdout=subprocess.PIPE)
    subprocess.run(
        ["docker", "run", "--rm", "-i", "-v", f"{volume}:{VOLUME_MOUNT}", COPY_IMAGE,
         "sh", "-c", f"mkdir -p {REPO_DIR} && tar -xf - -C {REPO_DIR} && chown -R 10001:10001 {VOLUME_MOUNT}"],
        stdin=tar.stdout, check=True, capture_output=True,
    )
    tar.wait()


def remove(volume: str, *containers: str) -> None:
    run(["docker", "rm", "-f", *containers])
    run(["docker", "volume", "rm", "-f", volume])
