'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { cssColor } = require('../src/theme');

test('unknown colors still throw', () => {
  assert.throws(() => cssColor('mauve'), /unknown color/);
});
