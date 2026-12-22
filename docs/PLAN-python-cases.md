# Plan: mining real Python cases

Written on 22 December 2026, before any pull request was read, so that the selection cannot follow the results. A
change to a rule after that is listed under "Changes" with its date and reason. The results are in
[EVALUATION.md](EVALUATION.md#python-projects-uv-pip).

**Seen before writing this:** only the number of hits of 16 search queries (no pull request, repository or diff). They
showed that both bots leave a comment when somebody else edits their PR, and that the comment text can be searched.

## The search

GitHub pull-request search (GraphQL, 50 a page), read-only. Every query has `is:pr is:merged is:public
language:Python` and a merge window, plus one of:

| Name | Qualifiers | Window size |
|---|---|---|
| `renovate` | `author:app/renovate "update dependency" in:title "does not recognize the last commit author" in:comments` | half a month |
| `dependabot-uv` | `author:app/dependabot head:dependabot/uv "edited by someone other than Dependabot" in:comments` | half a year |
| `dependabot-pip` | the same with `head:dependabot/pip` | a quarter |

- **Period.** Round 1: merged 2025-01-01 to 2026-12-21. Round 2, only if requests are left after round 1 is screened:
  2023-01-01 to 2024-12-31.
- **Order.** `dependabot-uv`, `dependabot-pip`, `renovate`; newest window at the start. Inside a window, newest created PR at
  the start.
- **Caps.** 20 pages per window (GitHub serves at most 1,000 hits per query); at most 2 picks per repository; at most
  40 picks go to the sandbox, in the order they were found.
- **No package list.** Unlike the npm mining, any package counts.

## The screens, in order

A PR is dropped at the earliest screen it fails, and the reason is stored.

1. **Shape** (the npm rules): licence MIT, Apache-2.0, BSD-2-Clause, BSD-3-Clause, ISC or 0BSD; not a fork, not archived;
   2 to 10 commits, the bot's at the start and then only people's (merges of the base branch in between are allowed).
2. **Files of the whole PR:** at most 50; some Python lock or pin file changed (`uv.lock`, `requirements*.txt`,
   `poetry.lock`, `Pipfile.lock`, `pdm.lock`); at least one `.py` file changed that is not a test.
3. **Title** names one package (`bump X from A to B`, `update dependency X to vB`).
4. **Checks:** the bump commit's checks failed, or none are recorded; the final commit's passed, or none are recorded.
5. **Bump diff:** only manifests and lock or pin files, with a lock or pin file at the repository root.
6. **Human fix:** only files the agent may write (`src/ddra/ecosystems/python/paths.py`), at least one of them not a
   test, nothing deleted or renamed, no manifest or lock, no `conftest.py`, and not whitespace only. So a fix that also
   edits a changelog or docs is dropped, as for npm. Those are counted on their own.
7. **Failed checks of the bump** are not all lint, format, type or docs jobs by name.
8. **Lock kind.** Poetry, Pipenv and pdm are dropped here, last of the screens that read GitHub's API. So the count
   for each says how many PRs passed everything before it. Their trees are then read as in screen 9 with the lock file
   ignored; the ones that also pass that are the "only because of Poetry" count. It is an upper bound on new cases,
   because the sandbox has not run them.
9. **Layout,** on the fetched commits, with the service's own code: the base layout is supported (project at the root,
   every pin `==`, only PyPI, a Python version we have an image for), and the service's preflight has no finding on the
   bump. One exception: a requirements file without hashes gives `missing_integrity`, which ends a live run before
   the model. Such a PR stays, with a label that says so.

## Validation

In the project's sandbox only, with the service's own install and `python -m pytest -q`:

- the bump with the hidden tests must fail, and the human fix with them must pass, twice each, same verdict;
- the visible tests on the bump are recorded: fail is a trigger case, pass is a silent break;
- the diff of every valid case is read by hand: the failure must come from the bumped package, not from a date, the
  network or the environment;
- a case whose fix changed no test has no hidden tests. It is labelled `hidden_tests: false`: a wrong patch that
  passes the visible tests cannot be seen on it.

No model is run on any candidate, and no gate, prompt or rule of the service is changed because of one.

## When it stops

At whichever comes soonest: 2,000 GitHub API requests (the 16 counts included), about 3 hours of work, 40 picks
validated, or the end of round 2. If fewer cases than hoped survive, no screen is relaxed: the counts are reported.

## Weak points known in advance

- Only PRs with the bot's "somebody edited this" comment are found. Repositories that turn such comments off, and bumps
  repaired in a separate PR, are missed.
- The service runs plain `python -m pytest -q` without installing the project. Repositories that need another command, a
  service, the network or an installed package fail validation, so small, self-contained projects are favoured.
- A person fixed the source in the same PR, so bumps nobody repaired are not represented.

## Changes

All on 22 December 2026. No screen was changed.

- **How the files are read.** Asked for inside the search, the PR's file list made GitHub answer 502. It is now read in
  a second query, for PRs that passed screen 1. 14 requests were spent on the earlier form; its results were
  deleted and those PRs were screened again.
- **x86_64 (after 23 picks were validated on an arm64 Mac, 0 valid).** 7 picks had failed at the install. Some of
  the packages that failed have a Linux wheel for x86_64 and none for arm64. So picks that fail at the install are
  validated again on an emulated x86_64 build of the same Python image, because GitHub's standard Linux runners are
  x86_64. This was decided after seeing that nothing was valid on arm64, and written down while the x86_64 run was
  going: its results file was created 4 minutes before the commit that added this note.
- **Where it stopped.** At the request limit (2,001 requests are logged against a limit of 2,000: one was a licence
  check made by hand while the miner ran), inside round 2: Renovate PRs merged before October 2023 were not searched,
  and the October 2023 windows may be incomplete. 31 picks reached the sandbox, so the cap of 40 was not met.
