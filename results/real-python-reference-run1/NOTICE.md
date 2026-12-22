# Third-party code this record names

This run uses the human (upstream) fix as the agent, at $0, on the one real Python case. The fix is referenced by
hash, not stored: `third_party` in the record names the file it wrote (path, sha256, size), the project, the commit and
the licence. The hidden tests of this case add no check
beyond the visible ones (the test change adds two `print` calls and swaps a comment), so `hidden_tests_pass: true` in the
record says no more than the visible tests do. The file remains under its own licence and copyright (the project's LICENSE file at that commit holds the
full notice).

| Case | Source | Project | Commit | Licence | Files |
|---|---|---|---|---|---|
| minedpy__tschm__pyhrp__279 | mined | https://github.com/tschm/pyhrp ([PR #279](https://github.com/tschm/pyhrp/pull/279)) | `552cfa969abb` | MIT | src/pyhrp/hrp.py |
