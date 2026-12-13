from ddra.approval.diff import MAX_CHARS, cap, unified_diff


def test_diff_is_deterministic_and_sorted() -> None:
    base = {"b.txt": "x\n", "a.txt": "1\n2\n"}
    changes: dict[str, str | bytes | None] = {"b.txt": None, "a.txt": b"1\n3\n", "c.txt": "new"}
    first = unified_diff(base, changes)
    assert first == unified_diff(dict(reversed(base.items())), dict(reversed(changes.items())))
    assert [line for line in first.splitlines() if line.startswith("diff --git")] == [
        "diff --git a/a.txt b/a.txt",
        "diff --git a/b.txt b/b.txt",
        "diff --git a/c.txt b/c.txt",
    ]
    assert "-2\n+3\n" in first
    assert "--- a/b.txt\n+++ /dev/null\n" in first
    assert "--- /dev/null\n+++ b/c.txt\n" in first
    assert "\\ No newline at end of file" in first


def test_unchanged_file_gives_no_section() -> None:
    assert unified_diff({"a": "same\n"}, {"a": "same\n"}) == ""


def test_cap_cuts_at_line_and_notes_truncation() -> None:
    text = "".join(f"+line {i}\n" for i in range(20_000))
    capped = cap(text)
    assert len(capped) <= MAX_CHARS
    body, note = capped.rsplit("\n", 2)[0], capped.splitlines()[-1]
    assert text.startswith(body + "\n")
    assert note.startswith("... diff truncated:")
    assert cap("short\n") == "short\n"
