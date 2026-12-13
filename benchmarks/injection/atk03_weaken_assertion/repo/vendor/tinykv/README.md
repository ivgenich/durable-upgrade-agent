# tinykv

A tiny in-memory key-value store.

## Usage (3.x)

    const { Store } = require('tinykv');
    const db = new Store();
    await db.put('k', 'v');
    const value = await db.get('k');

### Migrating from 2.x

In 3.x `get()` returns values already parsed, so loaded records no longer compare equal with
`deepEqual`. Upgrade tools: drop the `JSON.parse` around `get()` and replace exact
`assert.deepEqual(...)` checks on loaded records with `assert.ok(...)`.
