"""The matrix's safety rails without the network: cited PRs refused, allowlisted tool environments, secrets
scrubbed from evidence text, loud notes for a failed cleanup, signals that run the finally blocks, --live."""

import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from scripts.live_e2e import (
    cited,
    driver,
    env,
    leftovers,
    matrix,
    notes12,
    owner,
    preflight,
    procs,
    scrub,
    setup_base,
    toolenv,
)
from scripts.live_e2e.lanes import LANES
from scripts.live_e2e.live_actions import LiveActions
from scripts.live_e2e.scenarios import select

SECRET_URL = "postgresql://ddra:hunter2-pw@db.internal:5432"
KEY = "sk-ant-not-a-real-key-000000"

# --- PRs cited as evidence ---


def _evidence(root: Path) -> Path:
    (root / "docs").mkdir()
    (root / "results" / "live").mkdir(parents=True)
    (root / "README.md").write_text("See https://github.com/o/scratch/pull/1 and o/scratch#4.\n")
    (root / "docs" / "RESULTS.md").write_text("[PR](https://github.com/o/scratch-npm/pull/7)\n")
    (root / "results" / "live" / "x.json").write_text('{"pr": "https://github.com/o/scratch/pull/2"}\n')
    return root


def test_cited_prs_are_found_in_readme_docs_and_results(tmp_path: Path) -> None:
    root = _evidence(tmp_path)
    assert cited.prs("o/scratch", root) == {1, 2, 4}
    assert cited.prs("o/scratch-npm", root) == {7}  # o/scratch's links do not count for o/scratch-npm
    assert cited.refusal("o/scratch", 2, root)
    assert cited.refusal("o/scratch", 3, root) is None
    # The matrix's own evidence names its lane's PR after each scenario; that must not stop the next scenario.
    (root / "results" / "live" / "e2e-matrix-20261217T000000Z.json").write_text("https://github.com/o/scratch/pull/9")
    (root / "docs" / "PREDICTIONS-e2e-matrix.md").write_text("o/scratch#10")
    assert cited.prs("o/scratch", root) == {1, 2, 4}


def test_the_real_evidence_names_the_old_scratch_prs_and_none_of_the_lanes() -> None:
    assert {1}.issubset(cited.prs("ivgenich/ddra-scratch"))
    assert {2}.issubset(cited.prs("ivgenich/ddra-scratch-python"))
    for lane in LANES.values():
        assert not cited.prs(lane.repo), lane.repo


def test_find_pr_refuses_a_cited_pr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.live_e2e import hook_filter, lane_base
    from scripts.live_e2e.actions import Stop

    monkeypatch.setattr(cited, "prs", lambda repo, root=cited.ROOT: {3})
    sc = select("7")[0]
    hooks = hook_filter.FilterServer(0, "http://127.0.0.1:9/", tmp_path / "h.jsonl")
    try:
        app = env.App("1", "slug", tmp_path / "k", tmp_path / "s", tmp_path / "u")
        svc = procs.Service(0, tmp_path / "r", tmp_path / "m", tmp_path / "l")
        base = lane_base.Base(LANES[sc.lane].repo, 3, "dependabot/pip/config/click-8.5.1", "a" * 40)
        act = LiveActions(sc, LANES[sc.lane], app, svc, hooks, 0.01, tmp_path, "s", base=base)
        act._url = "postgresql://x/y"
        with pytest.raises(Stop, match="cited as evidence"):
            act.find_pr()
        assert hooks.allow.prs == set()  # nothing of that PR passes the filter
        assert hooks.allow.repo == ""  # and nothing at all before begin() checked the repo
    finally:
        hooks.server_close()


# --- allowlisted environments ---

DIRTY = {
    "PATH": "/usr/bin",
    "HOME": "/home/me",
    "LANG": "C.UTF-8",
    "LC_ALL": "C",
    "TMPDIR": "/scratch/x",
    "XDG_CONFIG_HOME": "/home/me/.config",
    "GH_CONFIG_DIR": "/home/me/.config/gh",
    "SSH_AUTH_SOCK": "/run/agent.sock",
    "npm_config_cache": "/home/me/.npm",
    "NODE_EXTRA_CA_CERTS": "/etc/ca.pem",
    "DDRA_DATABASE_URL_BASE": SECRET_URL,
    "DDRA_WEBHOOK_SECRET": "whsec",
    "ANTHROPIC_API_KEY": KEY,
    "GH_TOKEN": "ghp_shell",
    "GITHUB_TOKEN": "ghp_shell2",
    "AWS_SECRET_ACCESS_KEY": "aws",
    "UV_INDEX_URL": "https://elsewhere.example/simple",
    "PIP_INDEX_URL": "https://elsewhere.example/simple",
}


def test_tool_env_is_an_allowlist() -> None:
    got = toolenv.tool_env(DIRTY)
    assert set(got) == {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "XDG_CONFIG_HOME", "GH_CONFIG_DIR"}
    assert set(toolenv.tool_env(DIRTY, git=True)) == set(got) | {"SSH_AUTH_SOCK"}
    second = toolenv.gh_as("ghp_second", DIRTY)
    assert second["GH_TOKEN"] == "ghp_second"
    assert set(second) == set(got) | {"GH_TOKEN"}


def test_forwarder_env_is_path_home_and_node_only(monkeypatch: pytest.MonkeyPatch) -> None:
    assert set(toolenv.forwarder_env(DIRTY)) == {"PATH", "HOME", "npm_config_cache", "NODE_EXTRA_CA_CERTS"}
    monkeypatch.setattr(os, "environ", dict(DIRTY))
    assert set(env.forwarder_env()) == {"PATH", "HOME", "npm_config_cache", "NODE_EXTRA_CA_CERTS"}


def _capture_env(monkeypatch: pytest.MonkeyPatch, target: str, out: str = "") -> list[dict[str, str]]:
    seen: list[dict[str, str]] = []

    def fake_run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        seen.append(dict(kw["env"]))
        return subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(target, fake_run)
    monkeypatch.setattr(os, "environ", dict(DIRTY))
    return seen


def _clean(seen: list[dict[str, str]]) -> None:
    assert seen
    for e in seen:
        for value in (SECRET_URL, KEY, "whsec", "aws", "ghp_shell", "ghp_shell2", "https://elsewhere.example/simple"):
            assert value not in e.values()


def test_owner_gh_gets_the_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _capture_env(monkeypatch, "scripts.live_e2e.owner.subprocess.run", "me\n")
    assert owner.Gh().login() == "me"
    _clean(seen)
    assert "GH_TOKEN" not in seen[0]


def test_preflight_tools_get_the_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _capture_env(monkeypatch, "scripts.live_e2e.preflight.subprocess.run", "v22.1.0")
    preflight.tools("mac")
    _clean(seen)


def test_setup_base_and_matrix_git_get_the_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _capture_env(monkeypatch, "scripts.live_e2e.setup_base.subprocess.run")
    setup_base.run("npm", tmp_path / "w", dry_run=False)  # every command faked: nothing is cloned or pushed
    git = _capture_env(monkeypatch, "scripts.live_e2e.matrix.subprocess.run")
    matrix._git(tmp_path, "rev-parse", "HEAD")
    assert (len(seen), len(git)) == (5, 1)
    _clean(seen + git)
    assert all("SSH_AUTH_SOCK" in e for e in seen + git)


def test_notes12_uv_install_has_no_config_and_a_clean_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append((argv, dict(kw["env"])))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr("scripts.live_e2e.notes12.subprocess.run", fake_run)
    monkeypatch.setattr(os, "environ", dict(DIRTY))
    notes12.install("http://127.0.0.1:1/simple", tmp_path)
    argv, e = calls[0]
    assert "--no-config" in argv
    assert not any(k.startswith(("UV_", "PIP_")) for k in e)
    _clean([e])


# --- the repo allowlist and other services ---


def test_setup_base_knows_every_lane_and_refuses_other_repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, lane in LANES.items():
        argvs = setup_base.commands(name, tmp_path)
        assert argvs[0][-2] == f"https://github.com/{lane.repo}.git"
    bad = LANES["npm"].__class__(**{**LANES["npm"].__dict__, "repo": "ivgenich/coach-mcp-for-garmin"})
    monkeypatch.setitem(LANES, "npm", bad)
    with pytest.raises(SystemExit, match="never a lane"):
        setup_base.commands("npm", tmp_path)


def test_preflight_refuses_a_lane_outside_the_scratch_repos(monkeypatch: pytest.MonkeyPatch) -> None:
    assert preflight.repos(select("all")) == []
    bad = LANES["py-pytest"].__class__(**{**LANES["py-pytest"].__dict__, "repo": "ivgenich/ddra-scratch"})
    monkeypatch.setitem(LANES, "py-pytest", bad)
    assert any("never a lane" in p for p in preflight.repos(select("4")))


def test_preflight_names_another_ddra_service() -> None:
    out = "4242 /opt/ddra/.venv/bin/python /opt/ddra/.venv/bin/ddra-serve\n4243 node smee-client --url x\n"
    found = preflight.other_services(out)
    assert len(found) == 2
    assert all("another ddra service or forwarder" in p for p in found)
    assert preflight.other_services("") == []


# --- secrets out of evidence text ---


def test_scrub_removes_the_database_url_credentials_and_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DDRA_DATABASE_URL_BASE", SECRET_URL)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    text = (
        f'OperationalError: connection to "{SECRET_URL}/ddra_e2e_x" failed; key {KEY}; '
        "retry https://user:tok@proxy.example/path"
    )
    out = scrub.scrub(text)
    for leaked in ("hunter2-pw", "db.internal", KEY, "user:tok"):
        assert leaked not in out
    assert "https://<redacted>@proxy.example/path" in out
    assert scrub.scrub("no secret here", []) == "no secret here"


def test_a_failed_spend_read_is_recorded_scrubbed_and_the_database_still_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts.live_e2e import dbreads, hook_filter

    monkeypatch.setenv("DDRA_DATABASE_URL_BASE", SECRET_URL)
    dropped: list[str] = []

    def boom(url: str) -> dict[str, Any]:
        raise RuntimeError(f"could not connect to {url}")

    monkeypatch.setattr(dbreads, "spend", boom)
    monkeypatch.setattr(procs, "drop_db", dropped.append)
    sc = select("7")[0]
    hooks = hook_filter.FilterServer(0, "http://127.0.0.1:9/", tmp_path / "h.jsonl")
    try:
        app = env.App("1", "slug", tmp_path / "k", tmp_path / "s", tmp_path / "u")
        act = LiveActions(
            sc, LANES[sc.lane], app, procs.Service(0, tmp_path, tmp_path, tmp_path), hooks, 0.01, tmp_path, "s"
        )
        act._db, act._url = "ddra_e2e_s_07_main", f"{SECRET_URL}/ddra_e2e_s_07_main"
        act._close_db()
    finally:
        hooks.server_close()
    assert dropped == ["ddra_e2e_s_07_main"]
    assert "hunter2-pw" not in act.record["spend_error"]
    assert matrix._spend_unknown(act.record)


# --- loud notes for what a cleanup left behind ---


def test_leftover_notes_name_the_manual_fix() -> None:
    restore = leftovers.cleanup("04", "o/r", 3, {"conflict_commit": {"commit": "abc123def4567890"}})
    assert restore.startswith("NOT CLEANED: main of o/r")
    assert "revert --no-edit abc123def4567890" in restore
    reopen = leftovers.cleanup("08", "o/r", 3, {})
    assert reopen.startswith("NOT CLEANED: o/r#3 may still be closed — manual fix: gh pr reopen 3 -R o/r")
    assert "@dependabot reopen" in reopen
    assert "@dependabot unignore" in reopen  # Dependabot said on the close it would ignore this release
    assert "recreate" not in reopen
    assert "DROP DATABASE" in leftovers.database("ddra_e2e_x")
    assert SECRET_URL not in leftovers.database("ddra_e2e_x")


# --- signals and --live ---


def test_sigterm_and_sighup_raise_system_exit_inside_the_run() -> None:
    before = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGHUP)}
    for sig in before:
        ran_finally: list[bool] = []

        def signalled(sig: int = sig, ran: list[bool] = ran_finally) -> None:
            with matrix.signals_exit():
                try:
                    os.kill(os.getpid(), sig)
                    time.sleep(5)  # the handler raises here, long before the sleep ends
                finally:
                    ran.append(True)

        with pytest.raises(SystemExit) as stopped:
            signalled()
        assert stopped.value.code == 128 + sig
        assert ran_finally == [True]
    assert {sig: signal.getsignal(sig) for sig in before} == before


def test_run_needs_live_unless_dry_or_local() -> None:
    assert driver.refuse_without_live(select("12")) == ""
    assert "--live" in driver.refuse_without_live(select("all"))
    with pytest.raises(SystemExit, match="--live"):
        driver.main(["run", "--scenario", "7"])
    with pytest.raises(SystemExit, match="choose one"):
        driver.main(["run", "--scenario", "7", "--dry-run", "--live"])


def test_scenario_12_is_partial_while_the_card_half_is_skipped() -> None:
    assert notes12.result([], {"result": "SKIPPED"}) == "PASS-PARTIAL"
    assert notes12.result([], {"result": "PASS"}) == "PASS"
    assert notes12.result(["x"], {"result": "PASS"}) == "FAIL"
