'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { headingAnchor } = require('../src/anchor');

test('heading anchors are slugs', () => {
  assert.equal(headingAnchor('Getting Started'), '#getting-started');
});
