'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { articleUrl } = require('../src/url');

test('article URLs carry a slug of the title', () => {
  assert.equal(articleUrl({ id: 7, title: 'Hello, World!' }), '/articles/7/hello-world');
});
