"""Shadow mode: new failing Dependabot PRs in public repos, registered before any repair, graded later against the
human's own fix. Read-only toward those repos: nothing here comments, pushes or opens anything (docs/SHADOW.md).

  discover  open, unfixed npm or yarn v1 Dependabot PRs whose CI failed -> one frozen "case" record each
  repair    the bench repair path on the frozen head, in the sandbox (paid; off unless the owner switches it on)
  grade     later: the human fix's changed tests become hidden tests; the stored patch is graded on them
  report    counts, gradeable n, repaired-and-correct with a 95% interval, cost; never pooled with other suites
"""
