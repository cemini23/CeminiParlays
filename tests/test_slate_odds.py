"""Odds-key loading and the Week slate cache. No live network and no real key."""

from __future__ import annotations

import json
import os
from pathlib import Path

from ceminiparlays.cli import main
from ceminiparlays.envfile import load_odds_api_key


def test_loader_copies_only_the_odds_key(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("THE_ODDS_API_KEY", raising=False)
    monkeypatch.delenv("ODDS_API_KEY", raising=False)
    monkeypatch.delenv("THEODDS_API_KEY", raising=False)
    secret = "unit-test-odds-key"
    path = tmp_path / "osint.env"
    path.write_text(
        f"ODDS_API_KEY={secret}\nUNRELATED_TOKEN=do-not-copy\n",
        encoding="utf-8",
    )
    source, name = load_odds_api_key([path])
    report = f"odds_key_source={source} odds_key_name={name}"
    assert source == str(path)
    assert name == "ODDS_API_KEY"
    assert secret not in report
    assert os.environ.get("UNRELATED_TOKEN") != "do-not-copy"
    monkeypatch.setenv("THE_ODDS_API_KEY", "from-env")
    source, name = load_odds_api_key([path])
    assert source == "environment"
    assert name == "THE_ODDS_API_KEY"
    assert os.environ["THE_ODDS_API_KEY"] == "from-env"


def test_cache_hit_does_not_call_the_network(tmp_path: Path, monkeypatch, capsys) -> None:
    raw = tmp_path / "odds_api_2026-12-13.json"
    lines = tmp_path / "hardrock_lines_2026-12-13.csv"
    raw.write_text(
        json.dumps(
            {
                "credits": {
                    "x-requests-used": "4",
                    "x-requests-remaining": "480",
                    "x-requests-last": "1",
                },
                "markets_returned": ["player_pass_yds"],
                "markets_skipped": ["totals_q3"],
            }
        ),
        encoding="utf-8",
    )
    lines.write_text("slate_id\n", encoding="utf-8")

    def boom(*_args, **_kwargs):
        raise AssertionError("network or key load")

    monkeypatch.setattr("ceminiparlays.odds_api.pull_hardrock_daytime", boom)
    monkeypatch.setattr("ceminiparlays.envfile.load_odds_api_key", boom)
    code = main(["slate-odds", "--date", "2026-12-13", "--out", str(tmp_path)])
    assert code == 0
    out = capsys.readouterr().out
    assert "odds_api=cached" in out
    assert "x-requests-remaining=480" in out
    assert "x-requests-used=4" in out
    assert "player_pass_yds:pass_yds" in out
    assert "unit-test-odds-key" not in out


def test_refresh_writes_a_cache_without_the_key(tmp_path: Path, monkeypatch, capsys) -> None:
    secret = "unit-test-odds-key"
    monkeypatch.setenv("THE_ODDS_API_KEY", secret)

    def fake(slate, api_key, **_kwargs):
        assert api_key == secret
        assert slate.isoformat() == "2026-12-13"
        return {
            "sport": "americanfootball_nfl",
            "bookmakers": "hardrockbet_fl,hardrockbet",
            "events": [{"id": "e1"}],
            "odds": [],
            "markets_requested": ["player_pass_yds"],
            "markets_skipped": ["totals_q3"],
            "markets_returned": [],
            "credits": {
                "x-requests-used": "2",
                "x-requests-remaining": "10",
                "x-requests-last": "1",
            },
            "notes": [],
        }

    monkeypatch.setattr("ceminiparlays.odds_api.pull_hardrock_daytime", fake)
    code = main(
        ["slate-odds", "--date", "2026-12-13", "--out", str(tmp_path), "--refresh-odds"]
    )
    assert code == 0
    text = (tmp_path / "odds_api_2026-12-13.json").read_text(encoding="utf-8")
    assert secret not in text
    assert "apikey" not in text.lower()
    out = capsys.readouterr().out
    assert secret not in out
    assert "x-requests-remaining=10" in out
    assert "odds_key_name=THE_ODDS_API_KEY" in out
    assert (tmp_path / "hardrock_lines_2026-12-13.csv").is_file()
