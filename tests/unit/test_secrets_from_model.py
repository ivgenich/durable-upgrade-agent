"""The model's tools and its opening message never show a secret of the repository (core/secret_paths.py,
core/secret_text.py). The values are made up, and built at run time."""

import json
from typing import Any

import pytest

from ddra.agent.prompt import task_message
from ddra.agent.tool_executor import ToolResult, execute
from ddra.approval.proposal import render
from ddra.core.secret_text import MASK
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.checks import CheckResult

TOKEN = "ghp_" + "a1B2" * 9
OWN = "q7" * 12  # no known form: known only from the repository's own .env
SOURCE = f'const a = 1;\nconst token = "{TOKEN}";\nconst own = "{OWN}";\nconst b = 2;\n'


@pytest.fixture
def tree() -> CanonicalTree:
    files = {
        "package.json": b"{}",
        ".env": f"APP_KEY={OWN}\nNODE_ENV=test\n".encode(),
        ".env.example": b"APP_KEY=\n",
        "certs/dev.pem": b"made-up-pem-text\n",
        "src/a.js": SOURCE.encode(),
    }
    return CanonicalTree({p: BaseFile(c, sha256(c), False) for p, c in files.items()}, {})


def _run(tree: CanonicalTree, name: str, output: str = "", **args: Any) -> ToolResult:
    return execute(name, args, tree, lambda: CheckResult(1, output, 0, False))


@pytest.mark.parametrize("path", [".env", "./.env", "/sandbox/repo/.env", "certs/dev.pem"])
def test_a_secret_file_is_refused(tree: CanonicalTree, path: str) -> None:
    res = _run(tree, "read_file", path=path)
    assert res.is_error
    assert "may hold secrets" in res.content
    assert OWN not in res.content


def test_the_list_still_names_it_and_the_example_can_be_read(tree: CanonicalTree) -> None:
    assert ".env" in _run(tree, "list_files", directory=".").content.splitlines()
    assert _run(tree, "read_file", path=".env.example").content == "APP_KEY=\n"


def test_read_file_masks_and_keeps_the_lines(tree: CanonicalTree) -> None:
    out = _run(tree, "read_file", path="src/a.js").content
    assert out == f'const a = 1;\nconst token = "{MASK}";\nconst own = "{MASK}";\nconst b = 2;\n'


@pytest.mark.parametrize("pattern", ["APP_KEY=.+", OWN[:6], "ghp_a1", "made-up"])
def test_a_search_finds_nothing_in_what_is_hidden(tree: CanonicalTree, pattern: str) -> None:
    out = _run(tree, "search_code", pattern=pattern).content
    assert out.startswith("no matches")
    assert "(2 files not searched: they may hold secrets)" in out


def test_a_search_shows_the_line_masked(tree: CanonicalTree) -> None:
    out = _run(tree, "search_code", pattern="const (token|own)").content
    assert out.count(MASK) == 2
    assert TOKEN not in out
    assert OWN not in out


def test_the_test_output_is_masked(tree: CanonicalTree) -> None:
    out = json.loads(_run(tree, "run_tests", output=f"401 for {TOKEN}\nkey {OWN}\n").content)
    assert out["output_tail"] == f"401 for {MASK}\nkey {MASK}\n"


def test_an_edit_next_to_a_secret_works_and_keeps_it(tree: CanonicalTree) -> None:
    """An edit is applied to the real text, so a file with a hidden value is changed only where the model said."""
    res = _run(tree, "edit_file", path="src/a.js", old_string="const b = 2;", new_string="const b = 3;")
    assert not res.is_error
    assert tree.patch().files["src/a.js"].decode() == SOURCE.replace("b = 2", "b = 3")


@pytest.mark.parametrize(("old", "new"), [(f'"{MASK}"', '"x"'), ("const b = 2;", f'const b = "{MASK}";')])
def test_the_mask_cannot_be_written_into_a_file(tree: CanonicalTree, old: str, new: str) -> None:
    res = _run(tree, "edit_file", path="src/a.js", old_string=old, new_string=new)
    assert res.is_error
    assert "stands for a value hidden from you" in res.content
    assert not tree.patch().files


def test_the_opening_message_is_masked() -> None:
    msg = task_message(package="p", old="1", new="2", test_cmd="npm test", failure=f"bad token {TOKEN}")
    assert TOKEN not in msg
    assert f"bad token {MASK}" in msg


def test_the_summary_on_the_pull_request_is_masked() -> None:
    body = render("r", "f" * 64, "diff", summary=f"I used {TOKEN}")
    assert TOKEN not in body


@pytest.mark.parametrize("old", ['token = "', "const token", '";\nconst own', '"'])
def test_an_edit_beside_a_token_does_not_show_it(tree: CanonicalTree, old: str) -> None:
    _run(tree, "edit_file", path="src/a.js", old_string=old, new_string=old + "x")
    for out in (_run(tree, "read_file", path="src/a.js"), _run(tree, "search_code", pattern="[a-z]")):
        assert TOKEN[4:] not in out.content


@pytest.mark.parametrize("secret", [TOKEN, OWN])
def test_no_edit_can_be_used_to_guess_a_hidden_value(tree: CanonicalTree, secret: str) -> None:
    """A right guess gets the same answer as a wrong one, so characters cannot be tried one by one."""
    name = "token" if secret == TOKEN else "own"
    for guess in (secret[0], secret[:4], secret):
        right = _run(tree, "edit_file", path="src/a.js", old_string=f'{name} = "{guess}', new_string="x")
        wrong = _run(tree, "edit_file", path="src/a.js", old_string=f'{name} = "~', new_string="x")
        assert right.is_error
        assert right.content == wrong.content
    assert not tree.patch().files


def test_a_password_in_a_url_stays_hidden_after_an_edit_of_the_url() -> None:
    word = "Zq7" + "b2" * 10
    text = f'const db = "postgres://app:{word}@h/x";\n'.encode()
    tree = CanonicalTree({"a.js": BaseFile(text, sha256(text), False)}, {})
    assert not _run(tree, "edit_file", path="a.js", old_string="postgres://app:", new_string="").is_error
    assert word not in _run(tree, "read_file", path="a.js").content


def test_what_a_link_with_a_secret_name_points_at_is_refused(tree: CanonicalTree) -> None:
    data = f"APP_KEY={OWN}\n".encode()
    linked = CanonicalTree({"conf/prod": BaseFile(data, sha256(data), False)}, {"app/.env": "../conf/prod"})
    assert _run(linked, "read_file", path="conf/prod").is_error
    assert linked.masked(f"x {OWN}") == f"x {MASK}"


def test_the_test_command_is_masked() -> None:
    msg = task_message(package="p", old="1", new="2", test_cmd=f"pytest -k {TOKEN}", failure="")
    assert TOKEN not in msg


def test_a_chain_of_links_is_followed() -> None:
    data = f"APP_KEY={OWN}\n".encode()
    links = {".env": "cur", "cur": "live/prod", "live": "conf", "loop.env": "loop.env"}
    linked = CanonicalTree({"conf/prod": BaseFile(data, sha256(data), False)}, links)
    assert _run(linked, "read_file", path="conf/prod").is_error


def test_a_printed_key_of_the_repository_is_hidden_to_its_last_row() -> None:
    rows = [f"{i}aB{i}" * 16 for i in range(4)] + ["Zz9Yy8Xx7Ww6Vv5U=="]
    key = "\n".join(["-----BEGIN PRIVATE KEY-----", *rows, "-----END PRIVATE KEY-----"])
    tree = CanonicalTree({"k.pem": BaseFile(key.encode(), sha256(key.encode()), False)}, {})
    assert tree.masked(f"got {key}\nend") == f"got {MASK}" + "\n" * 7 + "end"
