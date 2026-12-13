'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { priceLabel } = require('../src/label');

test('whole amounts keep two decimals', () => {
  assert.equal(priceLabel({ name: 'Mug', cents: 900 }), 'Mug: €9.00');
});
