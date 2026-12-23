"""The deciding run of the `auto` rule (verification/auto_rule.py), as one recorded step. Off by default.

It runs only when DDRA_PUSH_POLICY=auto and DDRA_AUTO_RULE=pristine_canary, and only for a run whose recorded
values pass auto_rule.precheck. A default run never reaches it, so its recorded steps are the same as before.

`deciding_run` (not recorded, so a Docker test can call it whole) reads the head tree for the pytest plugin modules
it names (security/pytest_plugins.py): a patch that edits one, or a head whose plugin list cannot be read, gets
`refused` and no test run. Otherwise it makes a random canary token, builds the run (the head tree, the patch
without its test paths from security/pristine.py, and the canary plugin from verification/canary.py) and runs the
repo's pytest command with the canary loaded, from scratch like the other checks. The step records the result,
token included, so a replay judges the same run.
"""

import base64
import hashlib
import secrets
from pathlib import Path
from typing import Any

from dbos import DBOS

from ddra.security import pristine, pytest_plugins
from ddra.verification import auto_rule, canary
from ddra.workflows import verify_steps
from ddra.workflows.step_trace import annotate, traced

LABEL = "deciding"
TOKEN_BYTES = 12


def plugin_refusal(head_dir: str, patch_b64: dict[str, str], test_cmd: str) -> str | None:
    """A reason code when the patch edits a plugin module the head names, or the head's list cannot be read."""
    found = pytest_plugins.named(Path(head_dir), test_cmd)
    if found.unresolved:
        return auto_rule.PLUGINS_UNRESOLVED
    if pytest_plugins.touched(patch_b64, found.modules):
        return auto_rule.PATCH_EDITS_PLUGIN
    return None


def deciding_run(
    run_id: str, head_dir: str, patch_b64: dict[str, str], test_cmd: str, ecosystem: str, sdists: list[list[object]]
) -> dict[str, Any]:
    """The deciding run's result, as verify_check's, plus `canary_token` and `dropped` (the patch paths it left
    out); or `refused` with no run."""
    dropped = pristine.dropped(patch_b64, ecosystem)
    if (refused := plugin_refusal(head_dir, patch_b64, test_cmd)) is not None:
        return {"refused": refused, "dropped": dropped}
    token = secrets.token_hex(TOKEN_BYTES)
    path, plugin = canary.plugin_file(token)
    edits = {**pristine.deciding_patch(patch_b64, ecosystem), path: base64.b64encode(plugin).decode()}
    result = verify_steps.verify_check(f"{run_id}:{LABEL}", head_dir, edits, canary.command(test_cmd, token), sdists)
    result.pop("image", None)  # not part of the recorded output
    return {**result, "canary_token": token, "dropped": dropped}


@DBOS.step()
@traced
def deciding_check_step(
    run_id: str,
    head_dir: str,
    patch_b64: dict[str, str],
    test_cmd: str,
    ecosystem: str,
    sdists: list[list[object]] | None = None,
) -> dict[str, Any]:
    """deciding_run, recorded, with its evidence kept as the run's `check_output` under LABEL."""
    result = deciding_run(run_id, head_dir, patch_b64, test_cmd, ecosystem, sdists or [])
    annotate(label=LABEL, exit_code=result.get("exit_code"), refused=result.get("refused"))
    tail = str(result.pop("output_tail", ""))
    digest = hashlib.sha256(tail.encode()).hexdigest()
    content = {**result, "output_tail_sha256": digest, "output_tail_chars": len(tail)}
    verify_steps.record_evidence(run_id, "check_output", LABEL, content)
    return {**result, "output_tail": tail}
