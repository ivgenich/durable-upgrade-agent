"""The deciding run of the `auto` rule (verification/auto_rule.py), as one recorded step. Off by default.

It runs only when DDRA_PUSH_POLICY=auto and DDRA_AUTO_RULE=pristine_canary, and only for a run whose recorded
values pass auto_rule.precheck. A default run never reaches it, so its recorded steps are the same as before.

The step makes a random canary token, builds the run (the head tree, the patch without its test paths from
security/pristine.py, and the canary plugin from verification/canary.py) and runs the repo's pytest command with
the canary loaded, from scratch like the other checks. The token is part of the recorded output, so a replay
judges the same run.
"""

import base64
import hashlib
import secrets
from typing import Any

from dbos import DBOS

from ddra.security import pristine
from ddra.verification import canary
from ddra.workflows import verify_steps
from ddra.workflows.step_trace import annotate, traced

LABEL = "deciding"
TOKEN_BYTES = 12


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
    """The deciding run's result, as verify_check_step's, plus `canary_token` and `dropped` (the patch paths it
    left out)."""
    token = secrets.token_hex(TOKEN_BYTES)
    path, plugin = canary.plugin_file(token)
    edits = {**pristine.deciding_patch(patch_b64, ecosystem), path: base64.b64encode(plugin).decode()}
    key = f"{run_id}:{LABEL}"
    result = verify_steps.verify_check(key, head_dir, edits, canary.command(test_cmd, token), sdists or [])
    dropped = pristine.dropped(patch_b64, ecosystem)
    annotate(label=LABEL, exit_code=result["exit_code"], timed_out=result["timed_out"], dropped=len(dropped))
    tail = str(result.pop("output_tail", ""))
    content = {**result, "canary_token": token, "dropped": dropped}
    verify_steps.record_evidence(
        run_id,
        "check_output",
        LABEL,
        {**content, "output_tail_sha256": hashlib.sha256(tail.encode()).hexdigest(), "output_tail_chars": len(tail)},
    )
    return {**content, "output_tail": tail}
