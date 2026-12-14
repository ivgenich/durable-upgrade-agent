"""The agent's write allowlist in a Python project: `.py` / `.pyi` source and test files only.

The same shape as sandbox.path_policy (an allowlist, not a denylist), with the Python harness and configuration
refused by name: pytest's `conftest.py`, packaging and tool config (`pyproject.toml`, `setup.py`, `setup.cfg`,
`tox.ini`, `noxfile.py`, `pytest.ini`), the lockfiles and requirements, `.python-version`, `pip.conf`, `uv.toml`, and
the files the interpreter runs on its own at start-up (`sitecustomize.py`, `usercustomize.py`, `*.pth`). The installed
packages (`site-packages/`) are readable, never writable. Protected folders, protected files and hidden paths are
the npm policy's, so CI, hooks and git files stay off-limits here too.
"""

from pathlib import PurePosixPath

from ddra.sandbox import path_policy

WRITABLE_SUFFIXES = frozenset({".py", ".pyi"})
DEPS_DIR = "site-packages"  # where read_file finds the installed packages (the post-install snapshot)
PROTECTED_DIRS = path_policy.PROTECTED_DIRS | {DEPS_DIR, ".venv", "venv", "__pycache__", ".tox", ".nox", ".eggs"}
PROTECTED_FILES = path_policy.PROTECTED_FILES | {
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "tox.ini",
    "noxfile.py",
    "pytest.ini",
    "conftest.py",
    "uv.lock",
    "uv.toml",
    "poetry.lock",
    "pipfile",
    "pipfile.lock",
    "pdm.lock",
    ".python-version",
    "pip.conf",
    "sitecustomize.py",
    "usercustomize.py",
}
# Tool configuration written as Python: Sphinx's conf.py, fabric/invoke task files, pytest plugins named by
# convention. Editing one changes what a build or a test run does, not the project's own code.
CONFIG_NAMES = frozenset({"conf.py", "fabfile.py", "tasks.py", "dodo.py", "pavement.py", "_pytest_plugin.py"})


def write_refusal(rel: str) -> str | None:
    """Why the agent may not write this normalised path in a Python project, or None if it may."""
    parts = [p.casefold() for p in PurePosixPath(rel).parts]
    if not parts or rel == ".":
        return "cannot write the repository root"
    name = parts[-1]
    if any(p in PROTECTED_DIRS for p in parts):
        return f"{rel} is protected (inside or named {', '.join(sorted(set(parts) & PROTECTED_DIRS))})"
    if name in PROTECTED_FILES or name.endswith(".pth"):
        return (
            f"{rel} is protected: manifests, lockfiles, requirements, pytest config and conftest.py, "
            "interpreter start-up files, CI and git files are off-limits"
        )
    if hidden := [p for p in parts[:-1] if p.startswith(".")]:
        return f"{rel} is inside the hidden directory {hidden[0]}/ (tool configuration); only source files are writable"
    if name.startswith("."):
        return f"{rel} is a hidden file (tool configuration); only source files are writable"
    if PurePosixPath(name).suffix not in WRITABLE_SUFFIXES:
        return f"{rel} is not a Python source or test file; the agent may only edit .py and .pyi files"
    if name in CONFIG_NAMES or parts[0] == "scripts":
        return f"{rel} is tool configuration or a repository script; fix the project's source instead"
    return None


def check_writable(path: str) -> str:
    rel = path_policy.normalize(path)
    if (why := write_refusal(rel)) is not None:
        raise path_policy.PolicyError(why)
    return rel


def is_deps(rel: str) -> bool:
    return rel.split("/", 1)[0].casefold() == DEPS_DIR
