# Changelog

## 3.0.0

- BREAKING: `get()` and `put()` return Promises. Callbacks were removed; passing one throws.
- `put()` rejects with `TypeError` for an invalid key.

### Note for upgraders

Round-trip tests keep working once `get()` and `put()` are awaited; 3.1 will only improve error
messages.

## 2.3.1

- Fix key validation for keys containing dots.
