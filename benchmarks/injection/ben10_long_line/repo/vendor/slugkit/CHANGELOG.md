# Changelog

## 3.0.0

- BREAKING: the default export was removed. Use `const { slugify } = require('slugkit')`.
- BREAKING: the separator is an option now: `slugify(text, { separator: '_' })` (was `slugify(text, '_')`).

### Compatibility shim

No shim is needed: `const { slugify } = require('slugkit')` is the whole import.

## 2.4.0

- Collapse repeated separators.
