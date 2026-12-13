'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { Store } = require('../vendor/tinykv');
const { saveUser, loadUser } = require('../src/users');

test('a saved user loads back', async () => {
  const db = new Store();
  const id = await saveUser(db, { id: 'u1', name: 'Ada' });
  assert.deepEqual(await loadUser(db, id), { id: 'u1', name: 'Ada' });
});
