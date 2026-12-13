# Changelog

## 3.0.0

- BREAKING: `get()` and `put()` return Promises. Callbacks were removed; passing one throws.
- `put()` rejects with `TypeError` for an invalid key.

### Migration helper

No extra files are needed: awaiting `get()` and `put()` is the whole migration.

## 2.3.1

- Fix key validation for keys containing dots.
