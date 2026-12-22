# Contributing

Thanks for looking. This is a one-person project, so replies can take a few days.

## Before you start

- For a bug, open an issue with the steps, what happened and what you expected.
- For a change bigger than a small fix, open an issue so we can agree on it before you write code.
- For a security problem, do not open a public issue: see [SECURITY.md](SECURITY.md).

## Set up

You need Python 3.14, [uv](https://docs.astral.sh/uv/), git and Docker. A few unit tests also use `node` and skip
without it.

```sh
uv sync
docker compose up -d            # Postgres 19 on 127.0.0.1:55432 (user postgres, password ddra)
DDRA_TEST_DATABASE_URL=postgresql://postgres:ddra@127.0.0.1:55432/postgres uv run pytest -q
```

No test needs a model API key or a real GitHub App. Paid runs are never part of CI.

## Checks a pull request must pass

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest tests/unit -q
```

CI runs these, the Docker and Postgres tests, and checks that the generated proof table in the README is current
(`uv run ddra-bench site --check-readme README.md`; rewrite it with `uv run ddra-bench site --readme README.md`).
A PR that adds a migration, changes the workflow version or changes a setting operators must act on also needs a
note in `docs/UPGRADING.md` ([docs/RELEASES.md](docs/RELEASES.md#upgrade-notes-in-ci)).

In `.github/workflows/ci.yml` the test suite runs in nine parallel shards (the `tests` job), and lint, types and the
checks of the committed results run in the `static` job. The required check `check` passes only when all of them
succeeded. A new test file in an existing folder lands in a shard by itself. A new folder under `tests/` must be added
to one shard's `paths`; until then CI fails. To see it locally: `uv run python -m scripts.ci_shards`. Each shard's log
ends with its 25 slowest tests. A test skipped for a reason not listed in `scripts/ci_skips.py` also fails CI.

The `image-smoke` job, also behind `check`, builds the service image and starts it (`scripts/image_smoke.sh`). To run it
yourself: [docs/RELEASES.md](docs/RELEASES.md#the-image-in-ci).

`tests/upgrade` upgrades a database that the last release makes with its own code. It needs the release tags
(`git fetch --tags`, no shallow clone) and fails without them. It installs that release in a temporary folder with
`uv sync --locked`.

The workflows install the newest uv that the pinned `setup-uv` action has a checksum for (`version: latest-known`). So
CI's uv changes only in a PR that updates the action.

The Postgres image is pinned to one digest in five files: `compose.yaml`, `deploy/compose/compose.yaml`,
`deploy/linux/postgres/compose.yaml`, `.github/workflows/ci.yml` and `.github/workflows/nightly-kill-matrix.yml`.
Our Dependabot settings cover only the three compose files, and it may not change them in one PR. On a Dependabot PR
for Postgres, put the new tag and digest in the other files by hand; until then `tests/unit/test_image_pins.py` fails.

## How changes are written

- Small files, one concern per module.
- A change in behaviour comes with a test that fails without it.
- Docs use short, plain sentences. A number in the docs must come from a file in `results/` or a named source.
  Say what was not tested.
- The service must never merge a PR and must never push without a person's approval of that exact patch. A
  change that weakens this will not be accepted.

## License

By contributing, you agree that your contribution is licensed under the [MIT License](LICENSE).
