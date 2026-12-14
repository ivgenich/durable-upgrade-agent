"""What the miner searches for, and the GraphQL it reads each pull request with.

Search: GitHub commit search for squash-merge commits that the bot authored and a human co-authored
(`author:dependabot[bot] "Co-authored-by" "bump <pkg> from"`). GitHub writes a `Co-authored-by:` line for every
other author of the PR's commits, so these are bot PRs a human pushed to before the merge. PRs merged with a merge
commit or a rebase are not found this way (a known bias). One query per (bot, package).

The packages are ones whose major releases are known to change their API (ESM-only moves, renamed exports, removed
options), so a bump of them is more likely to need a source fix than a bump of a random package. That is a
selection bias, and the docs say so.
"""

import re
from urllib.parse import quote, urlencode

MERGED_SINCE = "2023-01-01"
PAGE_SIZE = 100

BOTS = {
    # bot login -> (commit search author, title phrase before the package name)
    "dependabot[bot]": ("dependabot[bot]", "bump {pkg} from"),
    "renovate[bot]": ("renovate[bot]", "update dependency {pkg} to v"),
}

PACKAGES = (
    "ajv", "archiver", "axios", "boxen",
    "camelcase", "chalk", "cheerio", "chokidar", "cli-table3", "commander", "cosmiconfig", "csv-parse", "date-fns",
    "del", "dotenv", "escape-string-regexp", "execa", "fast-xml-parser", "figures", "find-up", "fs-extra", "get-port",
    "glob", "globby", "got", "inquirer", "joi", "js-yaml", "jsdom", "jsonwebtoken", "ky", "log-symbols", "lru-cache",
    "luxon", "marked", "markdown-it", "meow", "mime", "minimatch", "nanoid", "node-fetch", "open", "ora", "p-limit",
    "p-queue", "p-retry", "pino", "pretty-bytes", "query-string", "read-pkg", "rimraf", "semver", "slugify",
    "string-width", "strip-ansi", "superagent", "tar", "tempy", "undici", "uuid", "write-file-atomic", "ws",
    "xml2js", "yaml", "yargs", "zod", "@types/node", "typescript", "eslint", "prettier", "mocha", "chai", "sinon",
    "jest", "ts-jest", "vitest", "nock", "@sindresorhus/is", "type-fest", "unified", "remark-parse",
    "mdast-util-to-string",
    "parse5", "htmlparser2", "postcss", "stylelint", "webpack", "rollup", "esbuild", "@babel/core", "ini", "diff",
    "@octokit/plugin-retry", "conf", "env-paths", "hosted-git-info", "normalize-package-data", "npm-package-arg",
    "validator", "ip", "ipaddr.js", "lodash-es", "rxjs", "immer", "redux", "graphql", "openai", "@anthropic-ai/sdk",
    "@octokit/rest", "@octokit/core", "@actions/core", "@actions/github",  # Actions repos: mostly fixes in dist/
)  # fmt: skip


def search_path(bot: str, pkg: str, page: int) -> str:
    """The REST commit-search path (query string encoded) for one page."""
    author, phrase = BOTS[bot]
    q = f'author:{author} "Co-authored-by" "{phrase.format(pkg=pkg)}" author-date:>={MERGED_SINCE}'
    return "search/commits?" + urlencode({"q": q, "per_page": PAGE_SIZE, "page": page}, quote_via=quote, safe="")


_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
PR_FIELDS = """
  number title url mergedAt
  author { login }
  repository { nameWithOwner isFork isArchived stargazerCount licenseInfo { spdxId } primaryLanguage { name } }
  commits(first: 10) { totalCount nodes { commit { oid committedDate parents(first: 2) { nodes { oid } }
    author { user { login } name } statusCheckRollup { state } } } }
"""


def pulls_query(refs: list[tuple[str, int]]) -> str:
    """One GraphQL query reading several PRs (aliases p0, p1, ...). Names are checked, so nothing is injected."""
    parts = []
    for i, (repo, number) in enumerate(refs):
        owner, name = repo.split("/", 1)
        if not (_NAME.fullmatch(owner) and _NAME.fullmatch(name)) or number <= 0:
            raise ValueError(f"bad PR reference {repo}#{number}")
        parts.append(
            f'p{i}: repository(owner: "{owner}", name: "{name}") {{ pullRequest(number: {number}) {{ ...PR }} }}'
        )
    return (
        "query {\n  rateLimit { cost remaining }\n  "
        + "\n  ".join(parts)
        + "\n}\nfragment PR on PullRequest {"
        + PR_FIELDS
        + "}\n"
    )
