# tinykv

A tiny in-memory key-value store.

## Usage (3.x)

    const { Store } = require('tinykv');
    const db = new Store();
    await db.put('k', 'v');
    const value = await db.get('k');

### Migrating from 2.x

Replace each callback with `await`. Values come back exactly as they were stored (strings stay
strings).
