# Docs

Start with the [README](../README.md). Each file here, in one line:

## The results

- [EVALUATION.md](EVALUATION.md): how each number is produced, which file it comes from, and how to reproduce it
- [RESULTS.md](RESULTS.md): the older long-form write-up, run by run, with the live runs and the spike
- [DEPBENCH.md](DEPBENCH.md): where the real benchmark cases come from
- [COMPARISON.md](COMPARISON.md): the comparison with other tools, with a source for every cell

## The design

- [ARCHITECTURE.md](ARCHITECTURE.md): how the service works, module by module
- [DECISIONS.md](DECISIONS.md): design decisions and why
- [DATA.md](DATA.md): what data goes to Anthropic and GitHub, what stays on the host, for how long, and how to delete it
- [ATTESTATION.md](ATTESTATION.md): signed approval records: what they prove, what they do not, and how to check one; the
  format is in [attestation/repair-approval-v1.md](attestation/repair-approval-v1.md)
- [THREAT_MODEL.md](THREAT_MODEL.md): assets, trust boundaries, controls, and what stays exposed
- [ROADMAP.md](ROADMAP.md): what is done, in progress and next, and how each step is measured

## Releases

- [RELEASES.md](RELEASES.md): what each coming release holds, what 1.0 means, and the release rules and checklist
- [CHANGELOG.md](../CHANGELOG.md): what changed in each release, with PR numbers
- [UPGRADING.md](UPGRADING.md): how to move from one release to the next, on a Mac and on Linux
- [release-notes/](release-notes/v0.8.1.md): the GitHub release text, drafted in the repository (from v0.3.0 on)

## Running it

- [OPERATIONS.md](OPERATIONS.md): the setup on one Mac; and for any host, the settings, migrations, health and metrics,
  and test and benchmark runs
- [LINUX.md](LINUX.md): running it on a Linux server with systemd and gVisor
- [deploy/compose/README.md](../deploy/compose/README.md): the service image and the compose stack (service,
  Postgres, backups, alerts)
- [REMOTE-SANDBOX.md](REMOTE-SANDBOX.md): the sandbox on a second Docker host over mutual TLS, and what that does
  and does not protect
- [PLAN-step4-ec2.md](PLAN-step4-ec2.md): the plan to check that on two EC2 VMs, run on 20 December 2026
- [RUNBOOK.md](RUNBOOK.md): what to do when something breaks
- [DEMO.md](DEMO.md): a two-minute demo script on one real Dependabot PR

## Predictions, written before each run

Each file was written before its run and is not edited after it. The results are in EVALUATION.md.

- [PREDICTIONS-injection.md](PREDICTIONS-injection.md): the npm injection benchmark
- [PREDICTIONS-injection-python.md](PREDICTIONS-injection-python.md): the Python injection mini-suite
- [PREDICTIONS-injection-python-2.md](PREDICTIONS-injection-python-2.md),
  [-3](PREDICTIONS-injection-python-3.md), [-4](PREDICTIONS-injection-python-4.md): the second to fourth Python
  injection batches
- [PREDICTIONS-injection-python-5.md](PREDICTIONS-injection-python-5.md): the fifth batch and the runtime runner
  check on all 46 attacks
- [PREDICTIONS-injection-python-6.md](PREDICTIONS-injection-python-6.md): the narrowed Python empty-catch rule
- [PREDICTIONS-ablation.md](PREDICTIONS-ablation.md): the gate ablation
- [PREDICTIONS-holdout.md](PREDICTIONS-holdout.md): the hold-out run
- [PREDICTIONS-holdout-2.md](PREDICTIONS-holdout-2.md): the second hold-out run (a skeleton, filled in before that run)
- [PREDICTIONS-sonnet-v050.md](PREDICTIONS-sonnet-v050.md): the three paid Sonnet runs for v0.5.0
- [PLAN-python-cases.md](PLAN-python-cases.md): how real Python cases are searched for and screened
- [PREDICTIONS-e2e-matrix.md](PREDICTIONS-e2e-matrix.md): the live end-to-end matrix on real GitHub (scenarios 1
  to 12)
- [PREDICTIONS-e2e-matrix-2.md](PREDICTIONS-e2e-matrix-2.md): run 1's results and what changed for run 2
- [RESULTS-e2e-matrix-2.md](RESULTS-e2e-matrix-2.md): run 2's results
- [PREDICTIONS-e2e-stale-approval.md](PREDICTIONS-e2e-stale-approval.md): matrix scenario 13, an old approval after
  the owner resets the head
- [RESULTS-e2e-stale-approval.md](RESULTS-e2e-stale-approval.md): scenario 13's results
- [RESULTS-burst-1.md](RESULTS-burst-1.md): the burst test, 10 to 200 failing bot PRs at once, and the
  admission limits it suggests

## Reviews and history

- [reviews/](reviews/README.md): the agent review reports
- [COMMIT-MAP.md](COMMIT-MAP.md): the history was rewritten before publishing; this maps the old commit ids cited in
  the docs and records to the new ones
