# Third-party code these records name

This run (real-python-sonnet-5-6-v050-runP) is `claude-sonnet-5-6` on the two real Python cases (docs/PREDICTIONS-sonnet-v050.md, run P), at commit a4cae44, 22 December 2026.
Each record's `third_party` names the files the model's patch wrote (path, sha256, size), the project, the commit and
the licence. Where the last column says yes, the record also keeps the model's own edits as a unified diff
(`patch_diff`); its context lines (3 around each change) and removed lines are the only upstream text kept.
Where it says no, the diff was taken out of the record by hand after the run: it held 2,057 characters of upstream lines,
and this repo's limit is 2,048. The hashes stay.
The files remain under their own licences and copyright (each project's LICENSE file at that commit holds the full
notice). Same projects as `results/real-python-reference-run2/NOTICE.md`.

| Case | Source | Project | Commit | Licence | Files | Diff kept |
|---|---|---|---|---|---|---|
| minedpy__inverse__cert-host-scraper__334 | Mined | https://github.com/inverse/cert-host-scraper | `a2f8ca43bb58` | MIT | cert_host_scraper/mcp_server.py, tests/test_mcp.py | no |
| minedpy__tschm__pyhrp__279 | Mined | https://github.com/tschm/pyhrp | `552cfa969abb` | MIT | src/pyhrp/hrp.py | yes |
