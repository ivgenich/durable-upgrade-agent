"""Size limits for release-notes text. Planning values, not measured thresholds."""

MAX_RAW_BYTES = 2_000_000  # a larger file is not read at all
MAX_CLEAN_CHARS = 40_000  # the cleaned text is cut here (the tool result cap is the same)
MAX_LINE_CHARS = 400  # a longer line is cut, with a note of how much was left out
MAX_CONTROL_SHARE = 0.01  # more control characters than this share of the text means binary
MAX_CANDIDATES = 20  # edge inputs taken from one bumped range
MAX_CALL_CHARS = 300  # a longer call in the notes is not a candidate
