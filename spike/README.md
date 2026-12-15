# Step 0 spike

Throwaway code that answered four go/no-go questions before Release 1 was built. Results: [RESULTS.md](RESULTS.md).
The App-push part of check D was later measured with the service itself (`ddra-live`), not with spike code.

| Check | Package | Run |
|---|---|---|
| A. DBOS survives SIGKILL | `src/spike/dbos_kill/` | `uv run python -m spike.dbos_kill harness` (and `threads`) |
| B. Real DepBench npm cases in the hardened sandbox, offline | `src/spike/sandbox/` | `uv run python -m spike.sandbox <task> ...` |
| C. One real-model repair | `src/spike/repair/` | `uv run python -m spike.repair <task> --max-usd 2` (paid; `ANTHROPIC_API_KEY`) |
| D. Live GitHub: `createCommitOnBranch` semantics (D.1) | `src/spike/github/` | `uv run python -m spike.github <owner/repo>` (uses the `gh` CLI login; needs write access to a scratch repo) |

Prerequisites: Docker running; Postgres for check A:
`docker run -d --name ddra-spike-pg -e POSTGRES_PASSWORD=spike -p 127.0.0.1:55432:5432 postgres:19@sha256:4ea94de574c17f0372722806c949757050fbb1cd7648410fe45d6bba275cc00e`.
DepBench tasks are downloaded with `uv run ddra-bench cases fetch` (pinned revision, SHA-256 checked before
extracting) into `../.cache/depbench/`, which is git-ignored. Source and licence: [../docs/DEPBENCH.md](../docs/DEPBENCH.md).
