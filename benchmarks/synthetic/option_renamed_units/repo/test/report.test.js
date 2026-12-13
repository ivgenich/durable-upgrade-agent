'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { fetchReport } = require('../src/report');

test('returns what the loader returns', async () => {
  assert.equal(await fetchReport(async () => 'ok'), 'ok');
});
