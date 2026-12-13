'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { tokens } = require('../src/tokens');

test('splits a sentence into words', () => {
  assert.equal([...tokens('Hello brave new world')].length, 4);
});
