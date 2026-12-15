"""R1-05: a proposal stays within GitHub's comment limit, even with a long list of changed files in the summary."""

from ddra.approval.diff import unified_diff
from ddra.approval.proposal import COMMENT_MAX_CHARS, marker, render

RUN = "ddra:v1:acme/widget:1:" + "a" * 40
SHA = "f" * 64


def _many_files(n_files: int, path_len: int, lines: int) -> str:
    base, patch = {}, {}
    for i in range(n_files):
        stem = f"packages/app/src/f{i:03d}/"
        path = stem + "d" * (path_len - len(stem) - 3) + ".js"
        base[path] = "".join(f"const a{j} = lib.safeLoad(input{j});\n" for j in range(lines)).encode()
        patch[path] = base[path].replace(b"safeLoad", b"load")
    return unified_diff(base, patch)


def test_a_body_with_a_long_unnamed_file_list_is_cut_to_fit() -> None:
    # The review's shape: 79 files with 139-character paths, and a summary that names none of them.
    diff = _many_files(79, 139, 6)
    body = render(RUN, SHA, diff, summary="s" * 1500)
    assert len(body) <= COMMENT_MAX_CHARS
    assert body.startswith(marker(RUN, SHA))
    assert "#### Patch (exactly what would be pushed)" in body


def test_a_huge_note_is_cut_with_a_mark() -> None:
    diff = _many_files(400, 139, 1)
    body = render(RUN, SHA, diff, summary="fixed it")
    assert len(body) <= COMMENT_MAX_CHARS
    assert "cut to fit GitHub's comment limit" in body


def test_a_short_body_is_unchanged() -> None:
    diff = _many_files(2, 40, 2)
    body = render(RUN, SHA, diff, summary="Replaced safeLoad with load.")
    assert "cut to fit" not in body
    assert body.endswith("```\n")
