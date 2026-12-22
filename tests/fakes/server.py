"""FakeGitHub: an httpx.MockTransport over in-memory state, with a journal and fault injection."""

import hashlib
import time

import httpx

from tests.fakes import routes_rest
from tests.fakes.actors import ActorsMixin
from tests.fakes.faults import FaultKind, FaultRule, Faults
from tests.fakes.github_state import Commit, GitHubState, PullRequest, Repo, Review
from tests.fakes.journal import Journal
from tests.fakes.routes_graphql import ROUTE_COMMIT, create_commit_on_branch, route_name, unsupported
from tests.fakes.webhooks import WebhookFactory
from tests.fakes.wire import API, Ctx, Handler, error, json_response, not_found

PRIMARY_LIMIT = "API rate limit exceeded for installation ID 1. Check out the documentation for more details."
PRIMARY_LIMIT_DOCS = "https://docs.github.com/rest/overview/resources-in-the-rest-api#rate-limiting"
SECONDARY_LIMIT = (
    "You have exceeded a secondary rate limit. Please wait a few minutes before you try again. "
    "If you reach out to GitHub Support for help, please include the request ID."
)


class FakeGitHub(ActorsMixin):
    def __init__(self, *, seed: int = 0, author: str = "ddra-app[bot]", webhook_secret: str = "whsec") -> None:  # noqa: S107 - test-only secret
        self.state = GitHubState()
        self.journal = Journal()
        self.faults = Faults(seed)
        self.webhooks = WebhookFactory(webhook_secret, seed=seed)
        self.transport = httpx.MockTransport(self.handle)
        self._ctx = Ctx(self.state, self.journal, author)
        self.last_dropped: FaultRule | None = None  # set when a response is dropped after apply (read by asgi.py)

    def client(self, **kwargs: object) -> httpx.Client:
        """A plain httpx.Client against the fake; production code may build its own with `.transport`."""
        return httpx.Client(transport=self.transport, base_url=API, **kwargs)  # type: ignore[arg-type]

    # ---- request handling -------------------------------------------------------------------------

    def _resolve(self, request: httpx.Request) -> tuple[str, Handler, dict[str, str]] | None:
        if request.method == "POST" and request.url.path == "/graphql":
            name = route_name(request)
            return name, create_commit_on_branch if name == ROUTE_COMMIT else unsupported, {}
        return routes_rest.match(request.method, request.url.path)

    def handle(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        resolved = self._resolve(request)
        if resolved is None:
            self.journal.record_request(method, path, "unknown", "404")
            return not_found()
        name, handler, params = resolved
        fault = self.faults.pick(name)
        if fault is not None and fault.kind != FaultKind.DROP_RESPONSE_AFTER_APPLY:
            self.journal.record_request(method, path, name, f"fault:{fault.kind}")
            return self._fault_response(fault)
        response = handler(self._ctx, request, params)
        if fault is not None:
            self.journal.record_request(method, path, name, f"fault:{fault.kind}")
            self.last_dropped = fault
            if fault.error == "connect":
                raise httpx.ConnectError("Connection reset by peer (fake: applied, response lost)", request=request)
            raise httpx.ReadTimeout("The read operation timed out (fake: applied, response lost)", request=request)
        response = self._conditional(request, response)
        self.journal.record_request(method, path, name, str(response.status_code))
        return response

    @staticmethod
    def _conditional(request: httpx.Request, response: httpx.Response) -> httpx.Response:
        """GitHub's ETags on GET: a matching If-None-Match gets 304 with no body (and costs no rate limit)."""
        if request.method != "GET" or response.status_code != 200:
            return response
        etag = '"' + hashlib.sha256(response.content).hexdigest()[:32] + '"'
        if request.headers.get("if-none-match") == etag:
            return httpx.Response(304, headers={"etag": etag})
        response.headers["etag"] = etag
        return response

    @staticmethod
    def _fault_response(rule: FaultRule) -> httpx.Response:
        if rule.kind == FaultKind.RATE_LIMIT:
            headers = {
                "retry-after": str(rule.retry_after),
                "x-ratelimit-remaining": "0",
                "x-ratelimit-reset": str(int(time.time()) + rule.retry_after),
            }
            return json_response(rule.status, {"message": SECONDARY_LIMIT}, headers)
        if rule.kind == FaultKind.QUIET_RATE_LIMIT:
            return error(403, SECONDARY_LIMIT)
        if rule.kind == FaultKind.PRIMARY_RATE_LIMIT:
            headers = {
                "x-ratelimit-limit": "5000",
                "x-ratelimit-remaining": "0",
                "x-ratelimit-used": "5000",
                "x-ratelimit-reset": str(int(time.time()) + rule.reset_in),
                "x-ratelimit-resource": "core",
            }
            body = {"message": PRIMARY_LIMIT, "documentation_url": PRIMARY_LIMIT_DOCS}
            return json_response(rule.status, body, headers)
        if rule.status == 502:
            return json_response(502, {"message": "Server Error"})
        return error(rule.status, "Server Error")

    # ---- seeding and outside actors ---------------------------------------------------------------

    def seed_pr(
        self,
        repo: str = "acme/widget",
        *,
        number: int = 1,
        branch: str = "dependabot/npm_and_yarn/js-yaml-4.1.0",
        base: str = "main",
        base_files: dict[str, str] | None = None,
        head_files: dict[str, str] | None = None,
        author: str = "dependabot[bot]",
        title: str = "Bump js-yaml from 3.14.1 to 4.1.0",
    ) -> PullRequest:
        """A repo with `base` (one root commit) and a PR branch one commit ahead of it."""
        r = self.state.add_repo(repo)
        if base not in r.branches:
            files = base_files if base_files is not None else {"package.json": '{"dependencies": {}}\n'}
            self.state.create_commit(r, branch=base, message="initial", author="octocat", additions=files)
        r.move_branch(branch, r.branches[base])
        bump = head_files if head_files is not None else {"package.json": '{"dependencies": {"js-yaml": "4.1.0"}}\n'}
        head = self.state.create_commit(r, branch=branch, message="Bump dependency", author=author, additions=bump)
        pr = PullRequest(number=number, head_ref=branch, base_ref=base, head_sha=head.oid, author=author, title=title)
        pr.created_at = head.date
        r.pulls[number] = pr
        return pr

    def repo(self, full_name: str = "acme/widget") -> Repo:
        found = self.state.repo(full_name)
        if found is None:
            raise KeyError(full_name)
        return found

    def push_external(
        self,
        branch: str,
        files: dict[str, str] | None = None,
        *,
        repo: str = "acme/widget",
        deletions: list[str] | None = None,
        message: str = "external push",
        author: str = "dependabot[bot]",
        committer: str = "web-flow",
        verified: bool = True,
        parent: str | None = None,
    ) -> Commit:
        """Someone else moves the branch (e.g. Dependabot rebases). Journaled as external_push, not commit.
        `committer`/`verified`: how GitHub shows it (a `git push` has the pusher as committer and is unsigned).
        `parent`: build on this commit instead of the branch tip (a force push of a sibling commit)."""
        r = self.repo(repo)
        if parent is not None:
            r.move_branch(branch, parent)
        commit = self.state.create_commit(
            r,
            branch=branch,
            message=message,
            author=author,
            additions=files or {"CHANGELOG.md": "rebased\n"},
            deletions=deletions,
            committer=committer,
            verified=verified,
        )
        self.journal.record_write("external_push", r.full_name, None, commit.oid)
        return commit

    def add_review(
        self, number: int, state: str, *, repo: str = "acme/widget", user: str = "maintainer", body: str = ""
    ) -> Review:
        r = self.repo(repo)
        pr = r.pulls[number]
        review = Review(self.state.tick(), state, body, user, pr.head_sha, self.state.now())
        r.reviews.setdefault(number, []).append(review)
        return review
