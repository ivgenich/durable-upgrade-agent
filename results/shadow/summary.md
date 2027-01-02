# Shadow mode summary

Shadow cases only, never pooled with the synthetic, real or hold-out suites.

| What | Count |
|---|---|
| Discovered (registered before repair) | 62 |
| Repaired / with a patch / accepted by the gates | 39 / 9 / 3 |
| Could not install in the sandbox (no model call) | 23 |
| Lockfile needs a host the sandbox blocks (no model call) | 0 |
| Correct / incorrect / not gradeable / pending / could not install / host blocked / not repaired | 0 / 0 / 13 / 26 / 23 / 0 / 0 |
| Correct among gradeable | 0 of 0 (nothing graded yet) |
| Wrong among accepted (false accepts) | 0 of 0 (nothing graded yet) |
| Cost booked against the caps | $3.5267 |

| Not gradeable because | Cases |
|---|---|
| the frozen head is no longer in the merged PR | 4 |
| closed without merge | 3 |
| superseded by bot PR #N | 3 |
| merged as the bot left it | 2 |
| human fix out of scope or not fetchable | 1 |
