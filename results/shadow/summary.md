# Shadow mode summary

Shadow cases only, never pooled with the synthetic, real or hold-out suites.

| What | Count |
|---|---|
| Discovered (registered before repair) | 58 |
| Repaired / with a patch / accepted by the gates | 38 / 9 / 3 |
| Could not install in the sandbox (no model call) | 20 |
| Lockfile needs a host the sandbox blocks (no model call) | 0 |
| Correct / incorrect / not gradeable / pending / could not install / host blocked / not repaired | 0 / 0 / 11 / 27 / 20 / 0 / 0 |
| Correct among gradeable | 0 of 0 (nothing graded yet) |
| Wrong among accepted (false accepts) | 0 of 0 (nothing graded yet) |
| Cost booked against the caps | $3.5267 |

| Not gradeable because | Cases |
|---|---|
| closed without merge | 3 |
| the frozen head is no longer in the merged PR | 3 |
| merged as the bot left it | 2 |
| superseded by bot PR #N | 2 |
| human fix out of scope or not fetchable | 1 |
