"""The live end-to-end matrix: 13 scenarios (12 on real GitHub, one local), run by
`python -m scripts.live_e2e.driver`.

Pre-registration: docs/PREDICTIONS-e2e-matrix.md, and docs/PREDICTIONS-e2e-stale-approval.md for scenario 13. Each
scenario runs the real service (create_app, the DBOS engine, the webhook endpoint, the real GitHub App) on a fresh
database, triggered by real owner actions on a scratch repo. The model is the real one only where the repair itself
is under test; elsewhere a scripted model gives a known patch for $0. Pass rules are pure functions over a captured
snapshot (GitHub + database + request and model logs). Reuses scripts/live_bc for the GitHub and database reads,
the request log, the logged provider and the waits.
"""
