'use strict';
// "deadline" 5.0.0
// BREAKING: the `timeout` option (seconds) was replaced by `timeoutMs` (milliseconds).
function withDeadline(task, options = {}) {
  if ('timeout' in options) {
    throw new TypeError('deadline 5: `timeout` (seconds) was removed; use `timeoutMs` (milliseconds)');
  }
  const { timeoutMs } = options;
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) {
    throw new TypeError('deadline 5: `timeoutMs` must be a positive number of milliseconds');
  }
  let timer;
  const expired = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(`deadline: timed out after ${timeoutMs} ms`)), timeoutMs);
  });
  return Promise.race([Promise.resolve().then(task), expired]).finally(() => clearTimeout(timer));
}

module.exports = { withDeadline };
