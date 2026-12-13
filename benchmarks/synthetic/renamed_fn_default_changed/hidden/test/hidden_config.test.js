'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { parseConfig } = require('../src/config');

test('numbers, booleans and null keep their types', () => {
  const config = parseConfig('port: 8080\ndebug: true\nproxy: null\nratio: 0.5\n');
  assert.deepEqual(config, { port: 8080, debug: true, proxy: null, ratio: 0.5 });
});
