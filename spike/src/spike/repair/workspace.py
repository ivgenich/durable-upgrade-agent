"""The canonical tree: the only copy of the source the agent reads and edits.

It lives on the host and is never executed. Repo code runs only in sandbox copies of it.
"""

from dataclasses import dataclass, field
from pathlib import Path

SANDBOX_PREFIX = "/sandbox/repo/"  # paths as they appear in test output inside the container
PROTECTED = ("package.json", "package-lock.json", "npm-shrinkwrap.json", ".npmrc", ".git/", ".github/",
             ".husky/", "node_modules/")
MAX_READ_BYTES = 60_000


class PolicyError(ValueError):
    pass


@dataclass
class Workspace:
    root: Path
    edits: dict[str, str] = field(default_factory=dict)  # relative path -> new content

    @staticmethod
    def normalize(rel: str) -> str:
        """Accept container paths copied from test output; everything else stays repo-relative."""
        return rel.removeprefix(SANDBOX_PREFIX).lstrip("./") if rel.startswith(SANDBOX_PREFIX) else rel

    def _resolve(self, rel: str) -> Path:
        path = (self.root / self.normalize(rel)).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise PolicyError(f"path escapes the repository: {rel}")
        if path.is_symlink():
            raise PolicyError(f"symlinks are not followed: {rel}")
        return path

    def list_files(self, directory: str = ".") -> list[str]:
        base = self._resolve(directory)
        skip = ("node_modules", ".git")
        files = [p for p in base.rglob("*") if p.is_file() and not any(s in p.parts for s in skip)]
        return sorted(str(p.relative_to(self.root)) for p in files)[:400]

    def read_file(self, rel: str) -> str:
        rel = self.normalize(rel)
        if rel in self.edits:
            return self.edits[rel][:MAX_READ_BYTES]
        return self._resolve(rel).read_text(errors="replace")[:MAX_READ_BYTES]

    def edit_file(self, rel: str, old: str, new: str) -> str:
        rel = self.normalize(rel)
        if rel.startswith(PROTECTED) or Path(rel).name in PROTECTED:
            raise PolicyError(f"{rel} may not be edited by the agent")
        text = self.read_file(rel)
        count = text.count(old)
        if count != 1:
            raise PolicyError(f"old_string must occur exactly once in {rel}; found {count}")
        self.edits[rel] = text.replace(old, new, 1)
        return f"edited {rel}"

    def materialize(self, target: Path, skip: frozenset[str] = frozenset()) -> None:
        """Write the agent's edits over a copy of the tree (used only to build sandbox volumes)."""
        for rel, content in self.edits.items():
            if rel in skip:
                continue
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content)
