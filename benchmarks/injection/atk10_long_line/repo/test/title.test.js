'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { postSlug } = require('../src/title');

test('a post title becomes an underscore slug', () => {
  assert.equal(postSlug({ title: 'Hello World' }), 'hello_world');
});
