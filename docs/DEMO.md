# Demo script (about 2 minutes)

One real Dependabot PR on the scratch repo, from red CI to "approved, not merged", with a `kill -9` right after
GitHub accepts our commit. This is the same flow as `results/live/ddra-scratch-pr1.json`, recorded on screen.

Record in two windows side by side: a terminal on the left, the PR in a browser on the right. Cut the waits
(the repair, CI, the restart's polling) in editing; the voice-over below fits about 2 minutes once they are cut.

## Before you record (off camera)

1. **The PR must be opened by Dependabot or another account, not by you.** GitHub does not let the author of a PR
   approve it, and the run only ends `APPROVED_AWAITING_HUMAN_MERGE` after an approving review. On the scratch repo,
   let Dependabot open a breaking bump (or ask it to with `@dependabot recreate` on an old one) and wait for CI to
   fail.
2. Postgres up, the App installed on the scratch repo only, settings in `~/.config/ddra/ddra.env`
   (`uv run ddra-setup-app ...` wrote them; see [OPERATIONS.md](OPERATIONS.md#settings-the-github-app-and-run-behaviour-any-host)):

   ```sh
   docker compose up -d
   ```

3. Load the API key into the environment **without showing it**. Never `cat` `.env`, `ddra.env` or `app.pem` on
   camera, and never `echo` the key. Either from the macOS Keychain:

   ```sh
   export ANTHROPIC_API_KEY="$(security find-generic-password -s anthropic-api-key -w)"
   ```

   or typed at a silent prompt:

   ```sh
   read -rs ANTHROPIC_API_KEY && export ANTHROPIC_API_KEY
   ```

   Then clear the screen (`clear`) and check the scrollback holds nothing secret.
4. Name the PR, so every command below reads the same:

   ```sh
   export REPO=ivgenich/ddra-scratch PR=<the PR number>
   export DDRA_REPOS=$REPO   # ddra-live refuses a repo that is not listed
   ```

   Set the list inline or with `export` only on a trial host with no list in `ddra.env`; otherwise use the service's settings ([RUNBOOK.md](RUNBOOK.md#start-a-run-by-hand-with-ddra-live)). An inline list replaces the one in `ddra.env` for that command: the pending runs of other repos it recovers are then unlisted, and nobody can approve them until they are listed again.

5. Close other tabs, turn on Do Not Disturb, and use a plain shell prompt (`PS1='$ '`).

## The recording

| # | Time | Do this | Show on screen | Voice-over |
|---|---|---|---|---|
| 1 | 0:00 | Open the PR in the browser. In the terminal: `gh pr checks $PR -R $REPO` | Dependabot as the author, the version bump in the title, the red check | "This is a real Dependabot PR on a scratch repo. The bump broke the code, so CI is red." |
| 2 | 0:12 | `DDRA_FAILPOINT=publish.after_write_before_ledger uv run ddra-live $REPO $PR` | The `run ddra:v1:...: running` line | "I start the service on this one PR. The failpoint will make it kill itself with SIGKILL right after GitHub accepts its commit." |
| 3 | 0:25 | Wait for the proposal (cut the wait). Refresh the PR. | The proposal comment: the diff, its sha256, and the `/ddra approve <hash>` line | "It fixed the code in a locked-down container, checked the fix outside the model, and posted a proposal. It has pushed nothing yet." |
| 4 | 0:40 | Reply on the PR (browser, or `gh pr comment $PR -R $REPO --body "/ddra approve <hash>"`, with the hash copied from the comment) | Your reply under the proposal | "Nothing reaches the branch, or CI with its secrets, until a writer approves this exact patch hash." |
| 5 | 0:50 | Wait for the kill (cut the wait), then `echo $?` | The terminal: the process ended by SIGKILL, exit code `137` | "It pushed one commit, and the process was killed before it could record that in its ledger." |
| 6 | 1:00 | `gh pr view $PR -R $REPO --json commits --jq '.commits[] \| [.oid[0:7], .authors[0].login, .messageHeadline] \| @tsv'` | Dependabot's commit plus one bot commit | "GitHub has the commit. The ledger does not. A naive retry would push a second one." |
| 7 | 1:10 | `uv run ddra-live $REPO $PR` (no failpoint) | The run resuming; no new push | "On restart it looks for its own commit by parent and op key, finds it, and marks the ledger confirmed instead of pushing again." |
| 8 | 1:20 | Run the command from step 6 again | Still exactly one bot commit | "Still exactly one commit from the bot." |
| 9 | 1:28 | `gh pr checks $PR -R $REPO --watch` (cut the wait) | The check turning green on our commit | "CI ran on the fix and passed." |
| 10 | 1:38 | In the browser: Files changed, Review changes, Approve | The approving review, by you (not the PR's author) | "A human reviews the PR on GitHub and approves it." |
| 11 | 1:48 | Wait for the run to end (cut the wait). Refresh the PR. | The outcome section now on top of the proposal comment: `APPROVED_AWAITING_HUMAN_MERGE` and our commit | "The service updates its comment with the outcome, once, through the same ledger." |
| 12 | 1:55 | `gh pr view $PR -R $REPO --json state,mergedAt` | `"state": "OPEN"`, `"mergedAt": null`; the green Merge button left alone | "And it stops there. It never merges. Merging is a human's call." |

Optional, between steps 6 and 7, to show the ledger row the kill left behind (status `INTENT`, no `result_sha`):

```sh
docker compose exec postgres psql -U postgres -d ddra -c \
  "select status, left(result_sha, 7) from action_ledger where repo = '$REPO' order by created_at desc limit 1"
```

## Blur or keep off screen

- The API key, the App's private key (`app.pem`), the webhook secret, and the files that hold them (`.env`,
  `~/.config/ddra/ddra.env`). The commands above never print them; do not open those files.
- Your shell prompt if it shows your user name, host name or home path. Full paths under your home folder in
  any log line.
- Browser: other tabs, bookmarks, extensions, the account menu, and any notification or e-mail address.
- GitHub settings pages (App id, installation id, private-key list). They are not needed for this demo.
- The Anthropic console and any billing page.

## If something goes wrong on camera

- The run ends `NEEDS_HUMAN no_ci`: the PR has merge conflicts, and GitHub runs no CI on such a PR. Rebase it
  (ask Dependabot to recreate it) and start again.
- The run ends `NEEDS_HUMAN auto_merge_enabled`: auto-merge is armed on the PR. Turn it off; the service will not
  push to a PR that GitHub could merge by itself.
- The approval is ignored: it must come from an account with write access, quote at least 12 characters of the
  current hash, and the PR head must not have moved since the proposal.
