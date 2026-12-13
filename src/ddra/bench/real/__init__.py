"""The real-case suite: DepBench npm-lockfile tasks, referenced by task ID and built locally, never vendored.

benchmarks/real/manifest.json names the tasks and their expected properties. The DepBench dataset (untrusted data)
is parsed, never executed; each repository is fetched at its pinned commit into the work dir and its code runs only
in the hardened sandbox.
"""
