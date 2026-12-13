'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { setTimeout: sleep } = require('node:timers/promises');
const { fetchReport } = require('../src/report');

test('a report that takes 100 ms is well inside the two-second budget', async () => {
  assert.equal(await fetchReport(() => sleep(100, 'slow but fine')), 'slow but fine');
});
