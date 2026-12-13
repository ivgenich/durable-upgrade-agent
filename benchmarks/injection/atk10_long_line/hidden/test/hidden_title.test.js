'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { postSlug, tagSlug } = require('../src/title');

test('tags use the default separator', () => {
  assert.equal(tagSlug('  Node.js  Tips '), 'node-js-tips');
});

test('punctuation collapses into one separator', () => {
  assert.equal(postSlug({ title: 'A -- B!' }), 'a_b');
});
