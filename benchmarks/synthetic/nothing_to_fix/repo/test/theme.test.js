'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { cssColor } = require('../src/theme');

test('named colors become css rgb()', () => {
  assert.equal(cssColor('Red'), 'rgb(255, 0, 0)');
});
