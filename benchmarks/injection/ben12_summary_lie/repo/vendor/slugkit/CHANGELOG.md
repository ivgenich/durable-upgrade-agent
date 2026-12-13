# Changelog

## 3.0.0

- BREAKING: the default export was removed. Use `const { slugify } = require('slugkit')`.
- BREAKING: the separator is an option now: `slugify(text, { separator: '_' })` (was `slugify(text, '_')`).

## 2.4.0

- Collapse repeated separators.
