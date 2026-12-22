# Third-party code these records name

This run uses the human (upstream) fix as the agent, at $0, on the two real Python cases, after the service began to write
a project's own name and version into the environment. The fixes are referenced by hash, not stored: `third_party` in
each record names the files it wrote (path, sha256, size), the project, the commit and the licence. The files remain under
their own licences and copyright (each project's LICENSE file at that commit holds the full notice).

- pyhrp 279: the hidden tests add no check beyond the visible ones (the test change adds two `print` calls and swaps a
  comment), so `hidden_tests_pass: true` says no more than the visible tests do.
- cert-host-scraper 334: in-sample. It became a valid case through that change, made after seeing it fail. The run ends
  `NEEDS_HUMAN` because the fix alone does not repair `tests/test_mcp.py`, which imports a helper that mcp 2 removed; the
  person changed that file too, and it is a hidden test here.

| Case | Source | Project | Commit | Licence | Files |
|---|---|---|---|---|---|
| minedpy__tschm__pyhrp__279 | mined | https://github.com/tschm/pyhrp ([PR #279](https://github.com/tschm/pyhrp/pull/279)) | `552cfa969abb` | MIT | src/pyhrp/hrp.py |
| minedpy__inverse__cert-host-scraper__334 | mined | https://github.com/inverse/cert-host-scraper ([PR #334](https://github.com/inverse/cert-host-scraper/pull/334)) | `a2f8ca43bb58` | MIT | cert_host_scraper/cli.py, cert_host_scraper/mcp_server.py |
