"""The matrix's plumbing without the network: the webhook filter, the owner's gh argv and token handling, the
service environment, the lane fixtures and the scripted patches."""

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

from scripts.live_e2e import env, hook_filter, lanes, owner, plays, scenarios, turns
from scripts.live_e2e.lanes import FIXTURES

# --- webhook filter ---


REPO = {"repository": {"full_name": "ivgenich/ddra-scratch-pytest"}}
ELSEWHERE = {"repository": {"full_name": "ivgenich/ddra-scratch-python"}}


def _allow() -> hook_filter.Allow:
    return hook_filter.Allow(repo="ivgenich/ddra-scratch-pytest", branch_has="dependabot/pip/config/click-", prs={2})


def test_filter_passes_only_the_lane_branch_and_pr() -> None:
    allow = _allow()
    ours = {**REPO, "pull_request": {"head": {"ref": "dependabot/pip/config/click-8.5.1"}}}
    other = {**REPO, "pull_request": {"head": {"ref": "dependabot/pip/config/packaging-26.4"}}}
    assert hook_filter.passes("pull_request", ours, allow)[0]
    assert not hook_filter.passes("pull_request", other, allow)[0]
    assert hook_filter.passes("issue_comment", {**REPO, "issue": {"number": 2}}, allow)[0]
    assert not hook_filter.passes("issue_comment", {**REPO, "issue": {"number": 1}}, allow)[0]
    assert hook_filter.passes("check_suite", REPO, allow)[0]
    assert not hook_filter.passes("pull_request", ours, hook_filter.Allow())[0]


@pytest.mark.parametrize(
    ("event", "body"),
    [
        ("pull_request", {"pull_request": {"head": {"ref": "dependabot/pip/config/click-8.5.1"}}}),
        ("issue_comment", {"issue": {"number": 2}}),
        ("check_suite", {"check_suite": {"head_sha": "a" * 40}}),
        ("check_run", {}),
        ("status", {"sha": "a" * 40}),
        ("ping", {}),
    ],
)
def test_filter_drops_every_event_of_another_repo(event: str, body: dict[str, Any]) -> None:
    allow = _allow()
    assert not hook_filter.passes(event, {**ELSEWHERE, **body}, allow)[0]
    assert not hook_filter.passes(event, body, allow)[0]  # no repository at all


def test_only_the_scratch_repos_are_lanes() -> None:
    assert {lane.repo for lane in lanes.LANES.values()} == lanes.ALLOWED_REPOS
    assert lanes.ALLOWED_REPOS.isdisjoint(lanes.FORBIDDEN_REPOS)
    for repo in lanes.ALLOWED_REPOS:
        assert lanes.repo_refusal(repo) is None
    for repo in ("ivgenich/coach-mcp-for-garmin", "ivgenich/ddra-scratch", "ivgenich/ddra-scratch-python", "x/y"):
        assert lanes.repo_refusal(repo)


def test_filter_forwards_body_and_signature_unchanged(tmp_path: Path) -> None:
    got: list[tuple[bytes, str | None]] = []

    class Target(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            got.append((self.rfile.read(int(self.headers["Content-Length"])), self.headers.get("X-Hub-Signature-256")))
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            return

    target = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    threading.Thread(target=target.serve_forever, daemon=True).start()
    server = hook_filter.start(0, f"http://127.0.0.1:{target.server_address[1]}/webhooks/github", tmp_path / "h.jsonl")
    server.allow = hook_filter.Allow(repo="ivgenich/ddra-scratch-pytest", branch_has="click-", prs={2})
    url = f"http://127.0.0.1:{server.server_address[1]}/webhooks/github"
    try:
        body = json.dumps({**REPO, "pull_request": {"head": {"ref": "dependabot/pip/config/click-8"}}}).encode()
        sig = {"X-GitHub-Event": "pull_request", "X-GitHub-Delivery": "d1", "X-Hub-Signature-256": "sha256=ab"}
        assert httpx.post(url, content=body, headers=sig).status_code == 202
        other = json.dumps({**REPO, "issue": {"number": 9}}).encode()
        assert httpx.post(url, content=other, headers={**sig, "X-GitHub-Event": "issue_comment"}).status_code == 202
    finally:
        server.shutdown()
        target.shutdown()
    assert got == [(body, "sha256=ab")]
    dropped = [json.loads(line) for line in (tmp_path / "h.jsonl").read_text().splitlines()]
    assert dropped == [{"event": "issue_comment", "delivery": "d1", "what": "dropped: comment on #9"}]


# --- owner writes ---


def test_owner_argv() -> None:
    assert owner.comment_argv("o/r", 2, "/ddra approve abc") == [
        "gh",
        "api",
        "-X",
        "POST",
        "repos/o/r/issues/2/comments",
        "-f",
        "body=/ddra approve abc",
    ]
    assert owner.state_argv("o/r", 2, "closed")[-1] == "state=closed"
    with pytest.raises(ValueError, match="merged"):
        owner.state_argv("o/r", 2, "merged")
    put = owner.put_file_argv("o/r", "a.txt", "hi\n", "s1", "m")
    assert "content=aGkK" in put
    assert "sha=s1" in put


def test_second_account_token_goes_to_gh_env_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    token = tmp_path / "token"
    token.write_text("ghp_not_a_real_token\n")
    seen: dict[str, Any] = {}

    def fake_run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        seen.update(argv=argv, env=kw["env"])
        return subprocess.CompletedProcess(argv, 1, "", "HTTP 403: Resource not accessible")

    monkeypatch.setattr("scripts.live_e2e.owner.subprocess.run", fake_run)
    monkeypatch.setenv("GITHUB_TOKEN", "owner-token")
    with pytest.raises(RuntimeError) as err:
        owner.Gh(token).comment("o/r", 2, "/ddra approve abc")
    assert seen["env"]["GH_TOKEN"] == "ghp_not_a_real_token"
    assert "GITHUB_TOKEN" not in seen["env"]
    assert "ghp_not_a_real_token" not in " ".join(seen["argv"])
    assert "ghp_not_a_real_token" not in str(err.value)


def test_second_account_needs_an_existing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(owner.SECOND_TOKEN_ENV, raising=False)
    assert owner.second_token_file() is None
    monkeypatch.setenv(owner.SECOND_TOKEN_ENV, str(tmp_path / "missing"))
    assert owner.second_token_file() is None


# --- environments ---


def _app(tmp_path: Path) -> env.App:
    (tmp_path / "webhook_secret").write_text("whsec\n")
    return env.App("1", "slug", tmp_path / "app.pem", tmp_path / "webhook_secret", tmp_path / "smee_url")


def test_service_env_and_what_is_shown(tmp_path: Path) -> None:
    sc = scenarios.SCENARIOS["01"]
    e = env.service_env(
        _app(tmp_path), sc, database_url="postgresql://u:pw@h/db", budget_usd=0.5, work_dir=tmp_path,
        phase="01:1", api_key="sk-test", on_host="linux",
    )  # fmt: skip
    assert e["DDRA_WEBHOOK_SECRET"] == "whsec"
    assert e["ANTHROPIC_API_KEY"] == "sk-test"
    assert e["DDRA_WEBHOOK_CATCH_UP_S"] == "0"
    assert e["DDRA_REPOS"] == "ivgenich/ddra-scratch-pytest"  # the allowlist: the lane's repo only
    assert (e["DDRA_SANDBOX_RUNTIME"], e["DDRA_REQUIRE_SANDBOX_RUNTIME"]) == ("runsc", "runsc")
    shown = json.dumps(env.shown(e))
    for secret in ("whsec", "pw", "sk-test", "slug"):
        assert secret not in shown


def test_scripted_service_gets_no_key_and_forwarder_no_secret(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sc = scenarios.SCENARIOS["07"]
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("DDRA_DATABASE_URL_BASE", "postgresql://u:pw@h")
    e = env.service_env(_app(tmp_path), sc, database_url="x", budget_usd=0.01, work_dir=tmp_path, phase="07:1")
    assert "ANTHROPIC_API_KEY" not in e
    assert "DDRA_DATABASE_URL_BASE" not in e
    assert "DDRA_SANDBOX_RUNTIME" not in e
    fwd = env.forwarder_env()
    assert not {"ANTHROPIC_API_KEY", "DDRA_DATABASE_URL_BASE", "DDRA_WEBHOOK_SECRET"} & set(fwd)


# --- lanes, fixtures and scripted patches ---


def _apply(script: str, fixture: str = "py-pytest") -> dict[str, str]:
    """Apply a script's edit_file calls to a lane's fixture, as the agent's tools would (each old_string must
    occur once)."""
    files: dict[str, str] = {}
    for turn in turns.SCRIPTS[script]:
        for call in turn.tool_calls:
            if call.name != "edit_file":
                continue
            path = call.input["path"]
            text = files.get(path) or (FIXTURES / fixture / path).read_text()
            assert text.count(call.input["old_string"]) == 1, (script, path)
            files[path] = text.replace(call.input["old_string"], call.input["new_string"])
    return files


def test_scripted_patches_apply_to_the_fixture() -> None:
    fixed = _apply("fix")
    assert set(fixed) == {"ext/width.py"}
    assert "shutil.get_terminal_size()" in fixed["ext/width.py"]
    assert "click" not in fixed["ext/width.py"]
    assert "print(" in _apply("fix_with_print")["ext/width.py"]  # what the CI lint rejects (scenario 9)
    assert set(_apply("fix_and_test_edit")) == {"ext/width.py", turns.TEST_FILE}  # a test path (scenario 11b)


def test_scenario_3_fixture_runs_unittest_per_test_and_the_rule_has_no_canary_for_it() -> None:
    """S1, from the code: `python -m unittest` is read per test (outcomes.runner), and auto_rule.precheck then
    routes the patch to a person with auto_rule_no_canary_for_runner (a canary exists for pytest only)."""
    from ddra.sandbox.canonical_tree import CanonicalTree
    from ddra.verification import auto_rule, outcomes

    tree = CanonicalTree.from_dir(FIXTURES / "py-unittest")
    assert tree.test_cmd.startswith("python -B -m unittest")
    status = outcomes.status(tree.test_cmd, tree.ecosystem, tree.npm_runner)
    assert status == "per_test"
    patch = set(_apply("fix", "py-unittest"))
    assert patch == {"ext/width.py"}
    # `dropped` (test files the patch edits) is empty: the scripted fix touches ext/width.py only.
    route = auto_rule.precheck(status, tree.ecosystem, tree.test_cmd, [], {}, {"t": "passed"})
    assert route == "auto_rule_no_canary_for_runner"
    pytest_tree = CanonicalTree.from_dir(FIXTURES / "py-pytest")  # the pytest lane goes on to the deciding run
    assert auto_rule.precheck("per_test", "pip", pytest_tree.test_cmd, [], {}, {"t": "passed"}) is None


@pytest.mark.parametrize(("fixture", "package"), [("py-unittest", "click"), ("npm", "js-yaml")])
def test_new_lane_fixtures_let_dependabot_bump_one_package_and_never_rebase(fixture: str, package: str) -> None:
    text = (FIXTURES / fixture / ".github" / "dependabot.yml").read_text()
    assert f"dependency-name: {package}" in text
    assert text.count("dependency-name:") == 1
    assert "rebase-strategy: disabled" in text


def test_npm_fixture_pins_js_yaml_3_and_calls_safe_load() -> None:
    data = json.loads((FIXTURES / "npm" / "package.json").read_text())
    assert data["dependencies"] == {"js-yaml": "3.14.1"}
    assert data["scripts"]["test"] == "node --test"
    lock = json.loads((FIXTURES / "npm" / "package-lock.json").read_text())
    assert lock["packages"]["node_modules/js-yaml"]["version"] == "3.14.1"
    assert "yaml.safeLoad(" in (FIXTURES / "npm" / "src" / "config.js").read_text()  # gone in js-yaml 4


def test_the_conflict_keeps_the_pin_and_restores_cleanly() -> None:
    original = (FIXTURES / "py-pytest" / lanes.CONFLICT_PATH).read_text()
    changed = lanes.conflicting(original)
    before = [line.strip(" \\") for line in original.splitlines() if "--hash=" in line]
    after = [line.strip(" \\") for line in changed.splitlines() if "--hash=" in line]
    assert after == before[::-1]
    assert changed.splitlines()[:2] == original.splitlines()[:2]  # the comment and the pin line stay
    assert changed.splitlines()[-1].endswith(before[0])  # the last line has no continuation
    assert lanes.conflicting(changed) == original


def test_wrong_hash_is_never_a_prefix() -> None:
    line = "/ddra approve 7afa8837053b"
    wrong = plays.wrong_hash(line)
    assert wrong.startswith("/ddra approve ")
    assert len(wrong) == len(line)
    assert not "7afa8837053b88a262945483a09be134535ee8b7f376e6c8dd1b2cb59afeef57".startswith(wrong.split()[-1])


def test_selection_and_order() -> None:
    assert [s.id for s in scenarios.select("all")] == list(scenarios.ORDER)
    assert [s.id for s in scenarios.select("8,4")] == ["04", "08"]
    with pytest.raises(ValueError, match="14"):
        scenarios.select("14")
    assert set(scenarios.ORDER) == set(scenarios.SCENARIOS)
    assert set(plays.PLAYS) == {i for i, s in scenarios.SCENARIOS.items() if s.lane != "local"}
