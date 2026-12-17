# ddra-scratch-pytest

Test repo for durable-upgrade-agent's live end-to-end matrix (scripts/live_e2e in that repo). A tiny package whose
pytest tests break when Dependabot bumps `click` past 8.0 (`click.get_terminal_size` was removed in 8.1).
Not for real use.

- `.github/ddra.toml` runs `python -B -m pytest -q tests`, so ddra checks each test's outcome.
- CI runs the tests and a lint step ddra does not run (`scripts/ci_lint.py`: no `print(` in `ext/`).
- Dependabot watches `click` only and never rebases on its own, so a push to `main` does not move the PR.
