# Shadow mode summary

Shadow cases only, never pooled with the synthetic, real or hold-out suites.

| What | Count |
|---|---|
| Discovered (registered before repair) | 48 |
| Repaired / with a patch / accepted by the gates | 30 / 5 / 2 |
| Could not install in the sandbox (no model call) | 18 |
| Lockfile needs a host the sandbox blocks (no model call) | 0 |
| Correct / incorrect / not gradeable / pending / could not install / host blocked / not repaired | 0 / 0 / 7 / 23 / 18 / 0 / 0 |
| Correct among gradeable | 0 of 0 (nothing graded yet) |
| Wrong among accepted (false accepts) | 0 of 0 (nothing graded yet) |
| Cost booked against the caps | $3.2387 |

| Not gradeable because | Cases |
|---|---|
| superseded by bot PR #N | 2 |
| the frozen head is no longer in the merged PR | 2 |
| closed without merge | 1 |
| human fix out of scope or not fetchable | 1 |
| merged as the bot left it | 1 |
