"""The Runtime applies the per-repo settings: the caps a run's call must fit, its push policy and its approvers."""

from ddra.core.repo_settings import Approver, InstallationEntry, RepoEntry, RepoPolicy
from ddra.pricing import load_prices
from ddra.storage.spend_scope import Cap
from ddra.workflows.runtime import Runtime

POLICY = RepoPolicy(
    repos={
        "acme/widget": RepoEntry(push_policy="auto", daily_budget_usd=2.0, approvers=[Approver(login="Wanda", id=583)]),
        "acme/docs": RepoEntry(),
    },
    installations={"4242": InstallationEntry(daily_budget_usd=5.0)},
    names=("Acme/Widget", "acme/docs"),
)


def _rt(**extra: object) -> Runtime:
    return Runtime(None, load_prices(), "postgresql://unused", **extra)  # type: ignore[arg-type]


def test_a_run_gets_its_installation_and_repo_caps_under_the_service_cap() -> None:
    rt = _rt(budget_usd_per_day=10.0, repo_policy=POLICY)
    assert rt.spend_caps_for("Acme/Widget", 4242) == (
        Cap("all", 10.0),
        Cap("installation", 5.0, "4242"),
        Cap("repo", 2.0, "acme/widget"),
    )
    assert rt.spend_caps_for("acme/docs", 4242) == (Cap("all", 10.0), Cap("installation", 5.0, "4242"))
    assert rt.spend_caps_for("acme/docs", 9) == (Cap("all", 10.0),)  # another installation: not 4242's cap


def test_an_unlisted_repo_gets_the_service_cap_only() -> None:
    assert _rt(budget_usd_per_day=10.0, repo_policy=POLICY).spend_caps_for("other/x", None) == (Cap("all", 10.0),)
    assert _rt(repo_policy=POLICY).spend_caps_for("other/x") == ()
    assert _rt(budget_usd_per_day=1.0).spend_caps_for("acme/widget", 4242) == (Cap("all", 1.0),)  # no settings


def test_the_push_policy_is_the_repos_and_only_narrows() -> None:
    auto = _rt(push_policy="auto", repo_policy=POLICY)
    assert auto.push_policy_for("acme/widget") == "auto"
    assert auto.push_policy_for("acme/docs") == "approve_first"
    assert auto.push_policy_for("other/x") == "approve_first"
    assert _rt(push_policy="approve_first", repo_policy=POLICY).push_policy_for("acme/widget") == "approve_first"
    assert _rt(push_policy="auto").push_policy_for("other/x") == "auto"  # no settings: the service's, as before


def test_the_approver_list_is_the_repos() -> None:
    rt = _rt(repo_policy=POLICY)
    assert rt.approvers_for("acme/widget") == frozenset({583})
    assert rt.approvers_for("acme/docs") is None
    assert rt.approvers_for("other/x") == frozenset()  # off the list: nobody may approve
    assert _rt().approvers_for("acme/widget") is None  # no settings (ddra-live): any writer
