# ddra-scratch-unittest

Test repo for durable-upgrade-agent's live end-to-end matrix (scripts/live_e2e in that repo). A tiny package whose
unittest tests break when Dependabot bumps `click` past 8.0 (`click.get_terminal_size` was removed in 8.1). Not
for real use.

- `.github/ddra.toml` runs `python -B -m unittest discover -s tests -t .`: ddra checks each test's outcome, but
  its auto rule has no canary for unittest, so every patch goes to a person.
- Dependabot watches `click` only and never rebases on its own.
