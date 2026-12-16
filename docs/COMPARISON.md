# Compared with other tools

Other tools also use an agent to fix dependency updates. This table compares what each one's docs say. Vendor
columns: their docs as of Dec 2026 (read 2026-12-15). "Not mentioned in the docs" means the page we read does not
say; it does not mean the tool lacks it. Our own numbers are in the [README](../README.md)'s headline table,
[docs/RESULTS.md](RESULTS.md) and [docs/EVALUATION.md](EVALUATION.md).

| | This project | GitLab: agentic breaking change resolution | GitHub: Dependabot alert assigned to Copilot | Azure DevOps: Copilot Autofix (preview) | JetBrains Air: dependency upgrade automation |
|---|---|---|---|---|---|
| Human approves the exact patch before push | Yes, by its hash, for every run (`auto`, push without approval, is turned off: [THREAT_MODEL](THREAT_MODEL.md#auto-is-off)) | No: commits to the MR branch; review before merge [[gl]] | No: pushes a draft PR; Actions wait for approval from someone with write access [[gh]] [[gh-risk]] | No: pushes a branch and opens a PR; you review and merge [[az]] | No: opens one PR for review [[air]] |
| Test-weakening checks enforced in code | Yes, heuristics with known bypasses ([THREAT_MODEL](THREAT_MODEL.md)) | Not mentioned in the docs [[gl]] | Not mentioned in the docs [[gh]] | Not mentioned in the docs [[az]] | Not mentioned in the docs [[air]] |
| Verification outside the agent | Base, head and head plus patch in a sandbox | Re-runs the pipeline after it commits [[gl]] | Project CI, after approval [[gh-risk]] | Not mentioned in the docs; you test before merge [[az]] | No: the agent runs the build and tests itself before the PR [[air]] |
| Network for repo code: registries only | Yes: no network for tests; installs through a registry-only proxy | Platform sandbox allows localhost and GitLab hosts by default, only on runners whose image supports it; not stated for this flow [[gl-sb]] | Copilot's agent firewall is on by default, with a registry allowlist; a repo can turn it off; other agents the alert can go to are not covered on the page [[gh-fw]] | Not mentioned in the docs [[az]] | Not mentioned in the docs [[air]] |
| Prompt-injection testing | 58 planted attacks, each with a clean twin ([RESULTS](RESULTS.md)) | A platform detection setting; no test results [[gl-th]] | Hidden characters filtered; no test results [[gh-risk]] | Not mentioned in the docs [[az]] | Not mentioned in the docs [[air]] |
| Crash-safe publish (write ledger, kill tests) | Yes, measured on a fake GitHub ([RESULTS](RESULTS.md)) | Not mentioned in the docs [[gl]] | Not mentioned in the docs [[gh]] | One active fix per alert and branch; crash behaviour not mentioned [[az]] | Not mentioned in the docs [[air]] |
| Published measured results | Yes ([RESULTS](RESULTS.md)) | Not mentioned in the docs [[gl]] | Not mentioned in the docs [[gh]] | Not mentioned in the docs [[az]] | Not mentioned in the docs [[air]] |
| Built into the platform | No: you run the service and a GitHub App | Yes, GitLab Ultimate, GA in 19.7 [[gl]] | Yes, GA; needs Code Security and a Copilot plan [[gh]] | Yes, preview; billed per AI credit [[az]] | Yes, a JetBrains Air template [[air]] |
| Ecosystems | npm, yarn v1, Python (uv, pip) at the repo root | Bundler, Maven, Gradle, Python and JS/TS package managers [[gl-blog]] | Not listed on the page [[gh]] | Dependency scanning alerts; no list on the page [[az]] | No list; Kotlin and Spring examples [[air]] |
| Friction | Every patch waits for a human, and the gates stop many correct human fixes ([EVALUATION](EVALUATION.md)) | Starts on its own when the pipeline fails [[gl]] | One step: "Assign to Agent" [[gh]] | One click: "Generate fix" [[az]] | Weekly schedule [[air]] |

[gl]: https://docs.gitlab.com/user/application_security/dependency_scanning/agentic-breaking-change-resolution/
[gl-sb]: https://docs.gitlab.com/user/duo_agent_platform/environment_sandbox/
[gl-th]: https://docs.gitlab.com/user/duo_agent_platform/security_threats/
[gl-blog]: https://about.gitlab.com/blog/dependency-scanning-auto-remediation/
[gh]: https://blog.github.com/changelog/2026-04-07-dependabot-alerts-are-now-assignable-to-ai-agents-for-remediation/
[gh-risk]: https://docs.github.com/en/copilot/concepts/agents/coding-agent/risks-and-mitigations
[gh-fw]: https://docs.github.com/en/copilot/how-tos/use-copilot-agents/coding-agent/customize-the-agent-firewall
[az]: https://learn.microsoft.com/en-us/azure/devops/repos/security/github-advanced-security-autofix
[air]: https://www.jetbrains.com/help/air/automate-dependency-upgrades.html

