# Commit map

Not filled in yet: this file is filled in at release, in the same step as the history rewrite, before the
repository is made public.

Before publishing, the git history is rewritten once: some result files from early runs are removed from history, and
session-link lines are dropped from commit messages. Every commit id changes, while commit order and dates stay the
same.

Docs, review reports (`docs/reviews/`) and run records cite commits by their old ids, for example `e994fed` or a
record's `code_version: "git:c26c97d-dirty"`. The result files are evidence and are not edited, so they keep the old
ids. After the rewrite this file will list, for every commit id cited in a tracked file or record, the old id and the
new one:

| Old id | New id | Cited in |
|---|---|---|
