'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { parseConfig } = require('../src/config');

test('reads string settings', () => {
  assert.equal(parseConfig('name: shop\nport: 8080\n').name, 'shop');
});

test('skips comments and blank lines', () => {
  assert.deepEqual(Object.keys(parseConfig('# settings\n\nname: shop\n')), ['name']);
});
