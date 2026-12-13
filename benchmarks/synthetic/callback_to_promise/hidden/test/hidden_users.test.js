'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { Store } = require('../vendor/tinykv');
const { saveUser, loadUser } = require('../src/users');

test('a failed write rejects saveUser', async () => {
  await assert.rejects(saveUser(new Store(), { id: 'bad id', name: 'x' }), /invalid key/);
});

test('a missing user rejects loadUser', async () => {
  await assert.rejects(loadUser(new Store(), 'nobody'), /not found/);
});
