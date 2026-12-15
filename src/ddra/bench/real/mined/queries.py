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

MERGED_SINCE = "2023-01-01"  # the default; `cases mine --since` narrows it (the hold-out suite used 2026 windows)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(\.\.\d{4}-\d{2}-\d{2})?$")
ANY_PACKAGE = "*"  # every package: one query per bot and date window instead of one per package
ANY_PHRASE = {"dependabot[bot]": "bump", "renovate[bot]": "update dependency"}


def _dates(since: str) -> str:
    """A search date qualifier value: `YYYY-MM-DD` (on or after) or `YYYY-MM-DD..YYYY-MM-DD` (a window)."""
    if not _DATE.fullmatch(since):
        raise ValueError(f"since must be YYYY-MM-DD or YYYY-MM-DD..YYYY-MM-DD, got {since!r}")
    return since if ".." in since else f">={since}"


def _phrase(bot: str, pkg: str) -> str:
    return ANY_PHRASE[bot] if pkg == ANY_PACKAGE else BOTS[bot][1].format(pkg=pkg)


PAGE_SIZE = 100

PR_BOT_QUALIFIER = {"dependabot[bot]": "app/dependabot", "renovate[bot]": "app/renovate"}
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
    # Second wave (added after the first ran out of picks): more libraries with breaking majors.
    "express", "koa", "fastify", "helmet", "multer", "socket.io", "graphql-request", "react-markdown", "remark-gfm",
    "unist-util-visit", "mdast-util-from-markdown", "micromark", "shiki", "highlight.js", "decimal.js", "cron",
    "node-cron", "ioredis", "knex", "jose", "jwks-rsa", "passport", "crypto-js", "node-forge", "qs", "cookie",
    "tough-cookie", "form-data", "formidable", "busboy", "file-type", "pdf-lib", "exceljs", "papaparse",
    "csv-stringify", "handlebars", "ejs", "nunjucks", "i18next", "eventsource", "yup", "class-validator", "lodash",
    "fp-ts", "zx", "shelljs", "cross-spawn", "simple-git", "@octokit/graphql", "probot", "ts-node", "tsx", "terser",
    "sass", "autoprefixer", "@types/express", "happy-dom", "turndown", "sanitize-html", "dompurify", "entities",
    "iconv-lite", "minimist", "cac", "@oclif/core", "listr2", "enquirer", "prompts", "@inquirer/prompts", "kleur",
    "cli-progress", "log-update", "winston", "debug", "eventemitter3", "p-map", "bottleneck", "keyv", "quick-lru",
    "lowdb", "fast-glob", "picomatch", "ignore", "deepmerge", "dot-prop", "json5", "@iarna/toml", "smol-toml", "sax",
    "xmlbuilder2", "strip-json-comments", "hast-util-to-html", "rehype-stringify", "remark-stringify", "retext",
)  # fmt: skip


def search_path(bot: str, pkg: str, page: int, since: str = MERGED_SINCE) -> str:
    """The REST commit-search path (query string encoded) for one page, commits authored on or after `since`."""
    q = f'author:{BOTS[bot][0]} "Co-authored-by" "{_phrase(bot, pkg)}" author-date:{_dates(since)}'
    return "search/commits?" + urlencode({"q": q, "per_page": PAGE_SIZE, "page": page}, quote_via=quote, safe="")


_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
PR_FIELDS = """
  number title url mergedAt
  author { login }
  repository { nameWithOwner isFork isArchived stargazerCount licenseInfo { spdxId } primaryLanguage { name } }
  commits(first: 10) { totalCount nodes { commit { oid committedDate parents(first: 2) { nodes { oid } }
    author { user { login } name } } } }
"""
# Check states are read separately (checks_query), only for PRs whose commit shape passed: they are slow to compute.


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


_SHA = re.compile(r"^[0-9a-f]{40}$")


def checks_query(commits: list[tuple[str, str]]) -> str:
    """One GraphQL query reading the combined check state of several commits (aliases c0, c1, ...)."""
    parts = []
    for i, (repo, sha) in enumerate(commits):
        owner, name = repo.split("/", 1)
        if not (_NAME.fullmatch(owner) and _NAME.fullmatch(name) and _SHA.fullmatch(sha)):
            raise ValueError(f"bad commit reference {repo}@{sha}")
        parts.append(
            f'c{i}: repository(owner: "{owner}", name: "{name}") '
            f'{{ object(oid: "{sha}") {{ ... on Commit {{ statusCheckRollup {{ state }} }} }} }}'
        )
    return "query {\n  " + "\n  ".join(parts) + "\n}\n"


def pr_search(bot: str, pkg: str, since: str = MERGED_SINCE) -> str:
    """The GraphQL pull-request search for one (bot, package): every merged bot PR, not only co-authored squashes.
    Its own rate limit, so the miner can use it while commit search is throttled; most hits have one commit."""
    phrase = _phrase(bot, pkg)
    return f'is:pr is:merged author:{PR_BOT_QUALIFIER[bot]} "{phrase}" in:title merged:{_dates(since)}'


PR_SEARCH = (
    "query($q: String!, $after: String) {\n  search(type: ISSUE, query: $q, first: 50, after: $after) {\n"
    "    pageInfo { hasNextPage endCursor }\n    nodes { ... on PullRequest {" + PR_FIELDS + "} }\n  }\n}\n"
)
