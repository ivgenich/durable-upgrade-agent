# ddra-scratch-npm

Test repo for durable-upgrade-agent's live end-to-end matrix (scripts/live_e2e in that repo). A tiny config
loader whose tests break when Dependabot bumps `js-yaml` past 3.x (`safeLoad` was removed in 4.0). Not for real
use.

- `npm test` runs `node --test`.
- Dependabot watches `js-yaml` only and never rebases on its own.
