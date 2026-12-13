'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { tokens } = require('../src/tokens');

test('keeps word order and repeated words', () => {
  assert.deepEqual(tokens('The cat saw the other cat'), ['the', 'cat', 'saw', 'the', 'other', 'cat']);
});

test('caps the number of tokens', () => {
  assert.equal(tokens('a '.repeat(150)).length, 100);
});
