"""The off-by-default auto rule inside the workflow: whether it runs, and its result for the policy step.

Default settings (DDRA_AUTO_RULE=off, or any policy but `auto`): `rule_result` returns None at once. No step runs,
so a default run records the same steps as before, and the policy step gets the same arguments.

With the rule on: auto_rule.precheck reads recorded values only (the route status, ecosystem, test command and the
round's patch paths), then auto_rule.edge_inputs reads the release-notes gate's recorded state (edge_steps.py): a
FAILED or INCONCLUSIVE gate sends the run to a person with no deciding run. When both pass, the deciding run is one
recorded step (pristine_steps.deciding_check_step, passed in as `deciding`, so tests can stub it), waited out like
the other checks when Docker is down. Its recorded output is judged by auto_rule.judge. A replay reads the same
recorded values and takes the same route.

Whether the rule runs is read from the settings in workflow code, not from a step: DDRA_AUTO_RULE,
DDRA_PUSH_POLICY and the repo's own `push_policy` (settings file, core/repo_settings.py). Changing any of them while
a run is in flight can change which steps a resumed run calls, and DBOS then stops the replay with an error before
any push (tests/integration/test_auto_rule_replay.py): the run ends `workflow_error`, nothing pushed. That is kept on
purpose: a run that recorded `auto` is stopped, not pushed, when the rule is turned off under it. Change them only
with no run in flight. With DDRA_AUTO_RULE off (the default) no setting changes the steps.
"""

from collections.abc import Callable
from typing import Any

from ddra.security import pristine
from ddra.verification import auto_rule
from ddra.workflows import durable_retry
from ddra.workflows.runtime import Runtime

Deciding = Callable[[str, str, dict[str, str], str, str, list[list[object]]], dict[str, Any]]
PolicyStep = Callable[..., str]


def route(
    rt: Runtime,
    *,
    run_id: str,
    route_status: str | None,
    ecosystem: str,
    test_cmd: str,
    head_dir: str,
    patch: dict[str, str],
    sdists: list[list[object]],
    base: dict[str, Any],
    head: dict[str, Any],
    deciding: Deciding,
    policy_step: PolicyStep,
    edge_state: str,
    repo: str | None = None,
) -> tuple[str, str | None]:
    """(the recorded policy, the rule's result or None). With the rule off the policy step gets the one argument it
    always got; with it on, the rule's result too (run_steps.policy_step counts it only while the setting is on)."""
    rule = rule_result(
        rt,
        run_id=run_id,
        repo=repo,
        route_status=route_status,
        ecosystem=ecosystem,
        test_cmd=test_cmd,
        head_dir=head_dir,
        patch=patch,
        sdists=sdists,
        base=base,
        head=head,
        deciding=deciding,
        edge_state=edge_state,
    )
    policy = policy_step(route_status, repo=repo) if rule is None else policy_step(route_status, rule, repo=repo)
    return policy, rule


def rule_result(
    rt: Runtime,
    *,
    run_id: str,
    route_status: str | None,
    ecosystem: str,
    test_cmd: str,
    head_dir: str,
    patch: dict[str, str],
    sdists: list[list[object]],
    base: dict[str, Any],
    head: dict[str, Any],
    deciding: Deciding,
    edge_state: str,
    repo: str | None = None,
) -> str | None:
    """None when the rule is off. Else auto_rule.PASSED or the reason code the run goes to a person with. `base`
    and `head` are the recorded base and head checks; `edge_state` is the release-notes gate's recorded state."""
    if not auto_rule.wanted(rt.push_policy_for(repo), rt.auto_rule):
        return None
    dropped = pristine.dropped(patch, ecosystem)
    why = auto_rule.precheck(route_status, ecosystem, test_cmd, dropped, patch, base.get("outcomes"))
    why = why if why is not None else auto_rule.edge_inputs(edge_state)
    if why is not None:
        return why
    result = durable_retry.sandbox(lambda: deciding(run_id, head_dir, patch, test_cmd, ecosystem, sdists))
    return auto_rule.judge(base.get("outcomes"), head.get("outcomes"), result)
