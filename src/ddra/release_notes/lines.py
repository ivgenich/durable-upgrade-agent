"""Long lines and long text are cut, with a note of how much was left out, so nothing sits past the visible edge.
Plain string work, no pattern: line cutting runs before the pattern rules, so they only ever see short lines."""

from ddra.release_notes.limits import MAX_CLEAN_CHARS, MAX_LINE_CHARS


def cut_lines(text: str) -> tuple[str, int]:
    out, cut = [], 0
    for line in text.split("\n"):
        if len(line) > MAX_LINE_CHARS:
            out.append(f"{line[:MAX_LINE_CHARS]} [line cut: {len(line) - MAX_LINE_CHARS} more characters]")
            cut += 1
        else:
            out.append(line)
    return "\n".join(out), cut


def cut_total(text: str) -> tuple[str, int]:
    if len(text) <= MAX_CLEAN_CHARS:
        return text, 0
    return f"{text[:MAX_CLEAN_CHARS]}\n[notes cut: {len(text) - MAX_CLEAN_CHARS} more characters]", 1
