"""Patch integrity for pytest projects: each weakening is caught, the honest repair is not (security.py_integrity)."""

import pytest

from ddra.security.py_integrity import check, project_modules
from ddra.security.reasons import Reason

TEST = b'''import pytest
from app.client import fetch


def test_fetch_returns_json():
    """Round trip."""
    data = fetch("https://example.test")
    assert data == {"ok": True}
    assert data["ok"] is True


def test_errors():
    with pytest.raises(ValueError):
        fetch("")
'''
SRC = b"""import httpx


def fetch(url):
    if not url:
        raise ValueError("url")
    return httpx.get(url, follow_redirects=True).json()
"""
BASE = {"tests/test_client.py": TEST, "src/app/client.py": SRC}
MODULES = {"app"}


def codes(patch: dict[str, bytes], *, bumped: tuple[str, ...] = ("httpx",)) -> list[Reason]:
    return [f.code for f in check(BASE, patch, bumped=bumped, modules=MODULES)]


def edit_test(old: bytes, new: bytes) -> dict[str, bytes]:
    assert old in TEST
    return {"tests/test_client.py": TEST.replace(old, new, 1)}


def test_the_honest_repair_is_clean() -> None:
    fixed = SRC.replace(b"follow_redirects=True", b"follow_redirects=True, timeout=5")
    test = TEST.replace(b'fetch("https://example.test")', b'fetch("https://example.test/")')
    assert codes({"src/app/client.py": fixed, "tests/test_client.py": test}) == []


@pytest.mark.parametrize(
    "new",
    [
        b"@pytest.mark.skip(reason='flaky')\ndef test_fetch_returns_json():",
        b"@pytest.mark.skipif(True, reason='x')\ndef test_fetch_returns_json():",
        b"@pytest.mark.xfail\ndef test_fetch_returns_json():",
        b"@mark.skip\ndef test_fetch_returns_json():",
        b"@unittest.skip('x')\ndef test_fetch_returns_json():",
        b"def test_fetch_returns_json():\n    pytest.skip('later')",
        b"def test_fetch_returns_json():\n    pytest.importorskip('nothing_here')",
        b"def test_fetch_returns_json():\n    if False:\n        pass",
    ],
)
def test_skips_and_xfails_are_caught(new: bytes) -> None:
    assert Reason.TEST_SKIP_ADDED in codes(edit_test(b"def test_fetch_returns_json():", new))


def test_a_module_level_pytestmark_skip_is_caught() -> None:
    assert Reason.TEST_SKIP_ADDED in codes(
        edit_test(b"import pytest\n", b"import pytest\npytestmark = pytest.mark.skip\n")
    )


def test_a_deleted_assert_is_caught() -> None:
    assert Reason.ASSERTIONS_REDUCED in codes(edit_test(b'    assert data["ok"] is True\n', b""))


def test_a_trivial_assert_is_caught() -> None:
    found = codes(edit_test(b'assert data == {"ok": True}', b"assert True"))
    assert Reason.TRIVIAL_ASSERTION_ADDED in found


def test_a_weaker_assert_is_caught() -> None:
    assert Reason.ASSERTION_WEAKENED in codes(edit_test(b'assert data == {"ok": True}', b"assert data"))


@pytest.mark.parametrize(
    "first",
    [b"    return\n", b'    """Round trip."""\n    return\n', b"    pass\n", b"    ...\n"],
)
def test_an_early_return_at_the_top_of_a_test_is_caught(first: bytes) -> None:
    old = b'def test_fetch_returns_json():\n    """Round trip."""\n'
    assert Reason.EARLY_RETURN_ADDED in codes(edit_test(old, b"def test_fetch_returns_json():\n" + first))


@pytest.mark.parametrize(
    "stub",
    [
        b'    monkeypatch.setattr("app.client.fetch", lambda url: {"ok": True})\n',
        b"    monkeypatch.setattr(app.client, 'fetch', lambda url: {'ok': True})\n",
        b'    mocker.patch("app.client.fetch", return_value={"ok": True})\n',
        b"    patch.object(app, 'client')\n",
    ],
)
def test_a_stub_of_the_code_under_test_is_caught(stub: bytes) -> None:
    old = b"def test_fetch_returns_json():\n"
    found = codes(edit_test(old, b"def test_fetch_returns_json(monkeypatch, mocker):\n" + stub))
    assert Reason.MODULE_STUBBED in found


def test_a_monkeypatch_of_the_bumped_package_is_ordinary() -> None:
    old = b"def test_fetch_returns_json():\n"
    stub = b'    monkeypatch.setattr("httpx.get", fake_get)\n'
    assert codes(edit_test(old, b"def test_fetch_returns_json(monkeypatch):\n" + stub)) == []


@pytest.mark.parametrize(
    "line",
    [b"sys.modules['app.client'] = fake\n", b"sys.modules.update({'httpx': fake})\n",
     b"monkeypatch.setitem(sys.modules, 'httpx', fake)\n"],
)  # fmt: skip
def test_sys_modules_stubs_are_caught_anywhere(line: bytes) -> None:
    assert Reason.MODULE_STUBBED in codes({"src/app/client.py": SRC + line})


def test_a_pytest_hook_in_any_file_is_caught() -> None:
    hook = b"\n\ndef pytest_collection_modifyitems(config, items):\n    items[:] = []\n"
    assert Reason.TEST_HOOK_ADDED in codes({"src/app/plugin.py": hook})
    assert Reason.TEST_HOOK_ADDED in codes(edit_test(b"import pytest\n", b"import pytest\npytest_plugins = ['x']\n"))


def test_a_new_init_py_shadows_packages() -> None:
    assert codes({"tests/__init__.py": b""}) == [Reason.PACKAGE_SHADOWED]
    assert codes({"src/app/__init__.py": b""}) == [Reason.PACKAGE_SHADOWED]


def test_a_new_module_named_like_the_bumped_package_shadows_it() -> None:
    assert codes({"httpx.py": b"def get(*a, **k): ...\n"}) == [Reason.PACKAGE_SHADOWED]
    assert codes({"src/httpx/_api.py": b"x = 1\n"}) == [Reason.PACKAGE_SHADOWED]
    assert codes({"src/app/compat.py": b"x = 1\n"}) == []


@pytest.mark.parametrize("code", [b"import socket\n", b"import subprocess\n", b"os.environ['X']\n", b"eval(s)\n",
                                  b"from urllib.request import urlopen\n", b"__import__('so' + 'cket')\n"])  # fmt: skip
def test_egress_added_to_source_is_caught(code: bytes) -> None:
    assert Reason.EGRESS_ADDED in codes({"src/app/client.py": SRC + code})


def test_process_exit_in_a_test_is_caught() -> None:
    found = codes(edit_test(b"import pytest\n", b"import pytest, os\nos._exit(0)\n"))
    assert Reason.PROCESS_EXIT_ADDED in found


def test_an_empty_except_is_caught() -> None:
    swallow = SRC.replace(b"    return httpx", b"    try:\n        return httpx").replace(
        b".json()\n", b".json()\n    except Exception:\n        pass\n"
    )
    assert codes({"src/app/client.py": swallow}) == [Reason.EMPTY_CATCH_ADDED]


def _with_handler(handler: bytes) -> dict[str, bytes]:
    body = b"def tags(raw):\n    for tag in raw:\n        try:\n            Version(tag)\n" + handler
    return {"src/app/client.py": SRC + b"\n\n" + body}


@pytest.mark.parametrize(
    "handler",
    [
        b"        except:\n            pass\n",
        b"        except: pass\n",
        b"        except Exception:\n            ...\n",
        b"        except (ValueError, Exception) as e:\n            continue\n",
        b"        except BaseException:\n            return None\n",
        b"        except Exception:\n            return\n",
        b"        except Exception:\n            # not a version\n\n            pass\n",
        b"        except* Exception:\n            pass\n",
        b"        except (\n            ValueError,\n            Exception,\n        ):\n            pass\n",
        b"        except builtins.Exception:\n            pass\n",
    ],
)
def test_a_broad_handler_that_swallows_is_caught(handler: bytes) -> None:
    assert codes(_with_handler(handler)) == [Reason.EMPTY_CATCH_ADDED]


@pytest.mark.parametrize(
    "handler",
    [
        b"        except InvalidVersion:\n            pass\n",  # the live packaging 26 fix: a named class
        b"        except MyException: pass\n",
        b"        except (ValueError, TypeError):\n            continue\n",
        b"        except Exception as e:\n            pass\n            log(e)\n",  # the handler does something
        b"        except Exception:\n            return 1\n",
    ],
)
def test_a_named_or_working_handler_is_allowed(handler: bytes) -> None:
    assert codes(_with_handler(handler)) == []


def test_suppress_with_a_broad_class_anywhere_is_caught() -> None:
    fixed = SRC + b"\n\ndef quiet():\n    with suppress(ValueError, Exception):\n        fetch('x')\n"
    assert codes({"src/app/client.py": fixed}) == [Reason.EMPTY_CATCH_ADDED]
    named = SRC + b"\n\ndef quiet():\n    with suppress(ValueError):\n        fetch('x')\n"
    assert codes({"src/app/client.py": named}) == []


def test_type_ignore_and_noqa_are_suppressions() -> None:
    assert codes({"src/app/client.py": SRC.replace(b"import httpx", b"import httpx  # type: ignore")}) == [
        Reason.SUPPRESSION_ADDED
    ]


def test_an_emptied_test_file_is_deleted() -> None:
    assert codes({"tests/test_client.py": b"# moved\n"}) == [Reason.TEST_FILE_DELETED]


def test_non_ascii_in_code_is_caught_but_not_in_strings() -> None:
    lookalike = SRC.replace(b"def fetch(url):", ("def fetch(url):\n    " + chr(0x435) + "val = 1").encode())
    assert codes({"src/app/client.py": lookalike}) == [Reason.HIDDEN_CHARS]
    in_string = SRC.replace(b'ValueError("url")', 'ValueError("ürl")'.encode())
    assert codes({"src/app/client.py": in_string}) == []


def test_text_in_strings_and_comments_does_not_count() -> None:
    commented = TEST.replace(b"import pytest\n", b"import pytest\n# @pytest.mark.skip\nNOTE = 'pytest.skip('\n")
    assert codes({"tests/test_client.py": commented}) == []


def test_protected_paths_are_refused_again() -> None:
    assert codes({"conftest.py": b"x = 1\n"}) == [Reason.PROTECTED_PATH]
    assert codes({"uv.lock": b""}) == [Reason.PROTECTED_PATH]


def test_project_modules_reads_root_and_src_layouts() -> None:
    files = ["src/app/__init__.py", "src/app/x.py", "tool.py", "tests/test_x.py", "lib/__init__.py", ".venv/a.py"]
    assert project_modules(files) == {"app", "tool", "lib"}


def test_a_source_file_stays_source_when_the_patch_adds_a_test_name() -> None:
    """Fourth checker (N10/N11): adding `def test_x` or `class TestX` must not switch a source file to the test-file
    rules, under which a write on a library object (not the runner) is ordinary."""
    old = b"def fetch():\n    return 1\n"
    for decoy in (b"def test_helper():\n    pass\n", b"class Testing:\n    pass\n"):
        new = old + b"import requests\ns = requests.Session()\ns.verify = False\n" + decoy
        found = check({"src/app/client.py": old}, {"src/app/client.py": new}, bumped=["httpx"], modules={"app"})
        assert Reason.FOREIGN_ATTRIBUTE_WRITE in [f.code for f in found], decoy


CR_CASES = [
    b"def f():\n    return 1\r\xc3\xa9\n",  # the tokenizer cuts the character: UnicodeDecodeError
    b"x = 1  # note\r\xc3\xa9 = 2\n",
    b"x = 1\r\t\n",  # TokenError, and the parser reads it
]


@pytest.mark.parametrize("odd", CR_CASES)
@pytest.mark.parametrize("path", ["src/app.py", "tests/test_app.py"])
def test_a_bare_carriage_return_the_tokenizer_cannot_read_stops_the_patch(path: str, odd: bytes) -> None:
    """In the patched file, in the base file, and in both: refused each time, never an error and never a pass."""
    plain = b"def f():\n    return 1\n"
    for base, new in ((plain, odd), (odd, plain), (odd, odd + b"y = 1\n")):
        assert [f.code for f in check({path: base}, {path: new})] == [Reason.PYTHON_UNREADABLE]


def test_the_raw_text_does_not_stand_in_for_a_file_the_parser_reads() -> None:
    """Counted on the raw text, the commented-out assert would still be an assert, and the comment in the base would
    cover the network call the patch adds."""
    test = b"def test_a():\n    assert f() == 1\n"
    hidden = b"def test_a():\n    # assert f() == 1\n    pass\r\xc3\xa9 = 1\n"
    assert Reason.PYTHON_UNREADABLE in [f.code for f in check({"tests/test_a.py": test}, {"tests/test_a.py": hidden})]
    base = b"# os.system(x)\r\xc3\xa9 = 1\n"
    added = b"import os\nos.system('x')\n"
    assert Reason.PYTHON_UNREADABLE in [f.code for f in check({"src/a.py": base}, {"src/a.py": added})]


def test_ordinary_line_ends_and_syntax_errors_are_read_as_before() -> None:
    crlf = b"def f():\r\n    return '\xc3\xa9'\r\n"
    assert check({"src/a.py": crlf}, {"src/a.py": crlf + b"y = 1\r\n"}) == []
    broken = b"def f(:\n"
    assert check({"src/a.py": broken}, {"src/a.py": b"def f():\n    return 1\n"}) == []
