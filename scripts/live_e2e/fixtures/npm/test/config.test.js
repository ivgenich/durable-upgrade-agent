'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { parseConfig } = require('../src/config');

test('parses a YAML mapping', () => {
  assert.deepEqual(parseConfig('name: demo\nretries: 3\n'), { name: 'demo', retries: 3 });
});

test('rejects a scalar document', () => {
  assert.throws(() => parseConfig('just a string'), /must be a YAML mapping/);
});
