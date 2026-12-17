"""The shadow CLI: paid repair stays off by default; grade and report keep their own arguments."""

from pathlib import Path

import pytest

from ddra.bench import cli
from ddra.shadow import ledger


def test_repair_is_off_without_the_switch(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                          tmp_path: Path) -> None:  # fmt: skip
    monkeypatch.delenv("DDRA_SHADOW_PAID", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-used")
    assert cli.main(["shadow", "repair", "--ledger", str(tmp_path / "l.jsonl")]) == 0
    assert "paid repair is off" in capsys.readouterr().out
    assert not (tmp_path / "l.jsonl").exists()


def test_report_runs_through_the_bench_cli(tmp_path: Path) -> None:
    (tmp_path / ledger.LEDGER).parent.mkdir(parents=True)
    (tmp_path / ledger.LEDGER).write_text("")
    assert cli.main(["shadow", "report", "--root", str(tmp_path)]) == 0
    assert (tmp_path / "results/shadow/summary.json").is_file()
    assert cli.main(["shadow", "report", "--root", str(tmp_path), "--check"]) == 0


def test_paid_repair_meters_the_provider_it_books_from(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The provider the agent calls reports to the same meter repair_all books failed cases from."""
    from ddra.bench import agents
    from ddra.shadow import repair, runtime
    from ddra.shadow.spend import MeteredProvider

    monkeypatch.setenv("DDRA_SHADOW_PAID", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")  # no call is made: repair_all is replaced below
    monkeypatch.setattr(runtime, "configure", lambda _env: "runc")
    seen: dict[str, object] = {}
    from ddra.agent import anthropic_provider

    real_client = anthropic_provider.make_client
    monkeypatch.setattr(anthropic_provider, "make_client",
                        lambda **kw: seen.update(sdk_retries=kw["sdk_retries"]) or real_client(**kw))  # fmt: skip
    monkeypatch.setattr(agents, "real", lambda *_a, **kw: seen.update(kw))
    monkeypatch.setattr(repair, "sandbox_attempt", lambda agent, **_kw: agent)

    def fake_repair_all(_path: Path, attempt: object, **kw: object) -> list[object]:
        attempt(None, None, None, "")  # type: ignore[operator]
        seen["meter"] = kw["meter"]
        return []

    monkeypatch.setattr(repair, "repair_all", fake_repair_all)
    assert cli.main(["shadow", "repair", "--ledger", str(tmp_path / "l.jsonl")]) == 0
    provider = seen["provider"]
    assert isinstance(provider, MeteredProvider)
    assert provider.meter is seen["meter"]
    assert seen["client"] is None
    assert seen["sdk_retries"] == 0  # a retry would be a call nobody records
    assert callable(seen["reserve"])  # the derived worst case, not the fixed $0.40


def test_paid_repair_refuses_a_model_with_no_price(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from ddra.shadow import runtime

    monkeypatch.setenv("DDRA_SHADOW_PAID", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")
    monkeypatch.setattr(runtime, "configure", lambda _env: "runc")
    with pytest.raises(SystemExit, match="has no price"):
        cli.main(["shadow", "repair", "--ledger", str(tmp_path / "l.jsonl"), "--agent", "claude-unpriced-0"])


def test_discover_skips_every_repository_already_in_the_ledger(monkeypatch: pytest.MonkeyPatch,
                                                               tmp_path: Path) -> None:  # fmt: skip
    """A later pass gets the ledger's repositories, so a second PR of the same repository is never registered."""
    from ddra.shadow import discover
    from tests.unit.shadow.test_repair import case

    path = tmp_path / "l.jsonl"
    ledger.append(path, [case(37)])
    seen: dict[str, object] = {}

    def fake(_gh: object, **kwargs: object) -> tuple[list[object], discover.PassStats]:
        seen.update(kwargs)
        return [], discover.PassStats()

    monkeypatch.setattr(discover, "discover", fake)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["shadow", "discover", "--ledger", str(path), "--dry-run"]) == 0
    assert seen["known"] == {"o/r#37"}
    assert seen["known_repos"] == {"o/r"}
