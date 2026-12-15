"""V3-02: every image constant (a name with IMAGE in it, set to a string) in the code that runs containers is pinned
by digest: the service, the spike, and the Docker-backed tests. A re-pushed tag cannot change what runs."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TREES = ("src", "spike/src", "tests/faults", "tests/e2e", "tests/sandbox")


def _image_constants() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for tree in TREES:
        for f in sorted((ROOT / tree).rglob("*.py")):
            for node in ast.walk(ast.parse(f.read_text())):
                if not isinstance(node, ast.Assign):
                    continue
                names = [t.id for t in node.targets if isinstance(t, ast.Name) and "IMAGE" in t.id]
                if not names:
                    continue
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    text = node.value.value
                elif isinstance(node.value, ast.JoinedStr):
                    text = "".join(str(v.value) for v in node.value.values if isinstance(v, ast.Constant))
                else:
                    continue  # a name or a call: checked where it is defined
                found.append((f"{f.relative_to(ROOT)}:{node.lineno}", text))
    return found


def test_every_image_constant_is_pinned_by_digest() -> None:
    constants = _image_constants()
    assert len(constants) >= 5  # the walk finds them at all
    assert [(where, text) for where, text in constants if "@sha256:" not in text] == []
