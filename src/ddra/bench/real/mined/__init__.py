"""Mined real cases: Dependabot and Renovate PRs on public GitHub where the bump broke the repo's tests and a human
fixed it in source on the same branch.

The miner reads GitHub only (search, pulls, commits, contents) through `gh api` GET requests, cached on disk.
Repositories and PR text are untrusted data: parsed, never followed, never run on the host. Accepted cases are
referenced in benchmarks/real/manifest.json by repo and commit SHAs and fetched at validation time.
"""
