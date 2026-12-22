"""Outside actors for the approval and observation tests: humans commenting, roles, CI reporting results."""

from tests.fakes.ci_state import ROLE_TO_PERMISSION, CheckRun, CommitStatus
from tests.fakes.github_state import GitHubState, IssueComment, Repo
from tests.fakes.journal import Journal


class ActorsMixin:
    state: GitHubState
    journal: Journal

    def repo(self, full_name: str = "acme/widget") -> Repo:
        raise NotImplementedError  # provided by FakeGitHub

    def add_comment(self, number: int, body: str, *, user: str, repo: str = "acme/widget") -> IssueComment:
        """A comment by someone other than the service. Journaled as external_comment, not comment."""
        r = self.repo(repo)
        c = IssueComment(id=self.state.tick(), body=body, user=user, created_at=self.state.now())
        r.comments.setdefault(number, []).append(c)
        self.journal.record_write("external_comment", r.full_name, None, str(c.id))
        return c

    def edit_external_comment(self, number: int, comment_id: int, body: str, *, repo: str = "acme/widget") -> None:
        """Someone edits their own comment: GitHub keeps created_at and moves updated_at."""
        c = next(c for c in self.repo(repo).comments[number] if c.id == comment_id)
        c.body, c.updated_at = body, self.state.now()

    def delete_branch(self, branch: str, *, repo: str = "acme/widget") -> None:
        """Someone deletes the branch: GitHub logs a branch_deletion and closes the open PRs from it."""
        r = self.repo(repo)
        event = {"id": len(r.activity) + 1, "ref": f"refs/heads/{branch}", "before": r.branches.pop(branch)}
        r.activity.append({**event, "after": "0" * 40, "activity_type": "branch_deletion"})
        for pr in r.pulls.values():
            if pr.head_ref == branch:
                pr.state = "closed"

    def set_role(self, user: str, role: str, *, repo: str = "acme/widget") -> None:
        """role_name: admin | maintain | write | triage | read | none."""
        if role not in ROLE_TO_PERMISSION:
            raise ValueError(role)
        self.repo(repo).roles[user] = role

    def add_check_run(
        self,
        sha: str,
        name: str,
        *,
        status: str = "completed",
        conclusion: str | None = "success",
        repo: str = "acme/widget",
    ) -> CheckRun:
        run = CheckRun(self.state.tick(), name, status, conclusion if status == "completed" else None)
        self.repo(repo).check_runs.setdefault(sha, []).append(run)
        return run

    def set_status(self, sha: str, context: str, state: str, *, repo: str = "acme/widget") -> CommitStatus:
        """Latest status per context wins, as in the combined-status endpoint."""
        statuses = self.repo(repo).statuses.setdefault(sha, [])
        statuses[:] = [s for s in statuses if s.context != context]
        status = CommitStatus(self.state.tick(), context, state)
        statuses.append(status)
        return status
