"""launchd agents for one Mac: render the templates in deploy/macos, load them with launchctl, report their state.

`install` writes each plist into ~/Library/LaunchAgents and runs `launchctl bootstrap gui/<uid> <plist>`
(after a `bootout` of an older copy); `uninstall` boots each out and removes its file; `status` asks
`launchctl print gui/<uid>/<label>`. Every launchctl call goes through an injected runner, and every path is a
parameter, so tests render into a temp dir and never touch launchd.
"""

import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from string import Template

# label -> template file name. Order: the service first, its helpers after.
AGENTS: dict[str, str] = {
    "com.ddra.serve": "com.ddra.serve.plist.template",
    "com.ddra.backup": "com.ddra.backup.plist.template",
    "com.ddra.notify": "com.ddra.notify.plist.template",
    "com.ddra.alert": "com.ddra.alert.plist.template",
}
# launchd agents start with a bare PATH; these add Docker Desktop's CLI, Homebrew and Homebrew's Postgres tools.
AGENT_PATH = (
    "/opt/homebrew/opt/postgresql@17/bin:/opt/homebrew/bin:/usr/local/bin:/Applications/Docker.app/Contents/Resources/bin"
    ":/usr/bin:/bin:/usr/sbin:/sbin"
)

Launchctl = Callable[[list[str]], tuple[int, str]]  # argv -> (exit code, output)


def run_launchctl(argv: list[str]) -> tuple[int, str]:
    done = subprocess.run(argv, capture_output=True, text=True, timeout=30, check=False)  # noqa: S603 - fixed argv
    return done.returncode, (done.stdout + done.stderr).strip()


@dataclass(frozen=True)
class Layout:
    templates: Path  # deploy/macos
    agents_dir: Path  # ~/Library/LaunchAgents
    bin_dir: Path  # the venv's bin (ddra-serve, ddra-mac)
    state_dir: Path  # working directory
    log_dir: Path
    path: str = AGENT_PATH


def render(layout: Layout, label: str) -> str:
    text = (layout.templates / AGENTS[label]).read_text()
    values = {
        "label": label,
        "bin_dir": str(layout.bin_dir),
        "state_dir": str(layout.state_dir),
        "log_dir": str(layout.log_dir),
        "path": layout.path,
    }
    for name, value in values.items():
        if any(c in value for c in "<>&"):
            raise ValueError(f"{name} contains an XML special character: {value!r}")
    return Template(text).substitute(values)


def plist_path(layout: Layout, label: str) -> Path:
    return layout.agents_dir / f"{label}.plist"


def domain(uid: int | None = None) -> str:
    return f"gui/{os.getuid() if uid is None else uid}"


def install(layout: Layout, launchctl: Launchctl = run_launchctl, *, uid: int | None = None) -> list[str]:
    """Render and load every agent. Returns one line per agent. Raises if launchctl refuses one."""
    for d in (layout.agents_dir, layout.state_dir, layout.log_dir):
        d.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for label in AGENTS:
        target = plist_path(layout, label)
        target.write_text(render(layout, label))
        target.chmod(0o644)
        launchctl(["launchctl", "bootout", f"{domain(uid)}/{label}"])  # an older copy; fails harmlessly if none
        rc, out = launchctl(["launchctl", "bootstrap", domain(uid), str(target)])
        if rc != 0:
            raise RuntimeError(f"launchctl bootstrap {label} failed (exit {rc}): {out[:300]}")
        lines.append(f"{label}: loaded from {target}")
    return lines


def uninstall(layout: Layout, launchctl: Launchctl = run_launchctl, *, uid: int | None = None) -> list[str]:
    lines: list[str] = []
    for label in AGENTS:
        rc, _out = launchctl(["launchctl", "bootout", f"{domain(uid)}/{label}"])
        target = plist_path(layout, label)
        existed = target.exists()
        target.unlink(missing_ok=True)
        lines.append(f"{label}: {'stopped' if rc == 0 else 'not loaded'}{', file removed' if existed else ''}")
    return lines


@dataclass(frozen=True)
class AgentState:
    label: str
    loaded: bool
    state: str | None = None  # launchd's word: running, not running, ...
    pid: int | None = None
    last_exit: str | None = None


def status(launchctl: Launchctl = run_launchctl, *, uid: int | None = None) -> list[AgentState]:
    found: list[AgentState] = []
    for label in AGENTS:
        rc, out = launchctl(["launchctl", "print", f"{domain(uid)}/{label}"])
        if rc != 0:
            found.append(AgentState(label, loaded=False))
            continue
        state = re.search(r"^\s*state = (.+)$", out, re.MULTILINE)
        pid = re.search(r"^\s*pid = (\d+)$", out, re.MULTILINE)
        last_exit = re.search(r"^\s*last exit code = (.+)$", out, re.MULTILINE)
        found.append(
            AgentState(
                label,
                loaded=True,
                state=state.group(1).strip() if state else None,
                pid=int(pid.group(1)) if pid else None,
                last_exit=last_exit.group(1).strip() if last_exit else None,
            )
        )
    return found
