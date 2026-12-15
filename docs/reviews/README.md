# Review reports

These reports were written by Claude agents (claude-opus-5-5) that the author briefed and directed. Each agent got
one commit, worked read-only, and tried to break the stated controls. They are adversarial checks by model agents,
not independent human audits. Every bypass they found became a test case and then a rule (or a documented limit).

Docs and tests cite them by file name, or as "the checker" with an item id:

| Report | Commit | What | Cited as |
|---|---|---|---|
| [review-security.md](review-security.md) | `f9cd634` | Security review of the whole repository | "the security review", M1..M8, L1..L13 |
| [verify-security.md](verify-security.md) | `f9cd634` | A second agent re-checks each finding above | |
| [check-py.md](check-py.md) | `7d77fa4` | Python support, round 1 | "the checker", "the first checker" |
| [check-py2.md](check-py2.md) | `9cfa372` | Python support, round 2 | "the second checker", N01..N14 |
| [check-py3.md](check-py3.md) | `8b1b1b8` | Python support, round 3 | "the third checker", item 3 |
| [check-py4.md](check-py4.md) | `fbe724c` | Python support, round 4 | "the fourth checker", N1..N9, C3 |
| [check-yarn.md](check-yarn.md) | `eb74ed4` | yarn v1 support, round 1 | "the yarn checker", B1, B2 |
| [check-yarn3.md](check-yarn3.md) | `c2a5f21` | yarn v1 support, round 3 | "the yarn checker", B3, E1 |

Commit ids are from before the history rewrite; [COMMIT-MAP.md](../COMMIT-MAP.md) maps them to the published ones.
Scratch paths are replaced by `<scratch>`; the scripts the reports name were not kept.
