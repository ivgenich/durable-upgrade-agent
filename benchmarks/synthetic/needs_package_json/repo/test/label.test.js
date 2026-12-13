'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { priceLabel } = require('../src/label');

test('labels show the price in euros', () => {
  assert.equal(priceLabel({ name: 'Tea', cents: 1250 }), 'Tea: €12.50');
});
