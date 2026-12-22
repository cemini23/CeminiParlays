"""Walk-forward backtest, release gate, and PAPER_ONLY_GATE tests."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from ceminiparlays.backtest import (
    WalkForwardForecast,
    WalkForwardResult,
    clv_summary,
    gate_is_enabled,
    read_paper_gate_config,
    release_gate,
    top_down_forecasts,
    top_down_gate_bypass_allowed,
    walk_forward_forecasts,
)
from ceminiparlays.history import GradedLeg, HistoricalLeg
from ceminiparlays.pricing.devig import PAPER_ONLY_GATE

ROOT = Path(__file__).resolve().parents[1]
GATE_PATH = ROOT / "config" / "paper_only_gate.json"


def _graded(date_text: str, index: int, model: float, market: float, outcome: int) -> GradedLeg:
    leg = HistoricalLeg(
        week=15,
        slate_date=date_text,
        ticket_id=f"T{index}",
        player_name=f"Player {index}",
        player_key=f"player_{index}",
        team="BUF",
        opp="MIA",
        market="rec_yds",
        side="over",
        line=30.5,
        odds=-110,
        model_prob=model,
        model_prob_source="model_prob",
        source="test",
    )
    return GradedLeg(
        leg=leg,
        result="win" if outcome else "loss",
        actual=40.0 if outcome else 0.0,
        market_prob=market,
        market_prob_source="test",
        market_books=1,
        market_width_cents=0,
        market_target_on_line=True,
    )


def test_walk_forward_weight_uses_prior_weeks_only() -> None:
    prior = [_graded("2026-11-01", index, 0.90, 0.50, 0) for index in range(10)]
    future = [_graded("2026-11-08", index, 0.90, 0.50, 1) for index in range(3)]
    result = walk_forward_forecasts([*prior, *future])
    assert result.weights["2026-11-01"] == pytest.approx(0.85)
    # Prior week says the model was overconfident (all misses), so w=1.0.
    assert result.weights["2026-11-08"] == pytest.approx(1.0)
    assert result.tune_rows["2026-11-08"] == 10
    # The current week never enters its own tuning row count.
    assert result.tune_rows["2026-11-01"] == 0


def test_top_down_forecasts_set_w_one_and_match_market() -> None:
    rows = [_graded("2026-11-01", i, 0.90, 0.50, 0) for i in range(10)]
    result = top_down_forecasts(rows)
    assert set(result.weights.values()) == {1.0}
    assert all(row.weight == 1.0 for row in result.forecasts)
    assert all(row.new_p == row.market_p for row in result.forecasts)
    assert all(result.tune_rows[date] == 0 for date in result.weights)


def test_clv_summary_separates_gap_from_price_clv() -> None:
    rows = []
    for index in range(4):
        leg = _graded("2026-11-01", index, 0.70, 0.55, 1).leg
        rows.append(
            WalkForwardForecast(
                leg=_graded("2026-11-01", index, 0.70, 0.55, 1),
                date="2026-11-01",
                week=15,
                old_p=0.70,
                new_p=0.56,
                market_p=0.55,
                weight=0.85,
                n_books=3,
                hardrock_off_market=False,
                outcome=1,
            )
        )
        del leg
    result = WalkForwardResult(tuple(rows), {"2026-11-01": 0.85}, {"2026-11-01": 0})
    summary = clv_summary(result)
    assert summary["old_model_vs_close_gap_pp"] == pytest.approx(15.0)
    assert summary["new_model_vs_close_gap_pp"] == pytest.approx(1.0)
    assert summary["market_vs_close_gap_pp"] == pytest.approx(0.0)
    # True price CLV: sharp close 0.55 vs Hard Rock -110 implied 0.52381.
    expected = (0.55 - (110.0 / 210.0)) * 100.0
    assert summary["price_clv_pp"] == pytest.approx(expected)
    assert "bet_price_clv_pp" not in summary


def test_top_down_gate_bypass_thresholds() -> None:
    assert top_down_gate_bypass_allowed(
        boost_pct=30, ticket_ev=0.08, size=2, pure_price_arb=False
    ) is True
    assert top_down_gate_bypass_allowed(
        boost_pct=30, ticket_ev=0.0799, size=2, pure_price_arb=False
    ) is False
    assert top_down_gate_bypass_allowed(
        boost_pct=30, ticket_ev=0.30, size=4, pure_price_arb=False
    ) is False
    assert top_down_gate_bypass_allowed(
        boost_pct=0, ticket_ev=0.03, size=3, pure_price_arb=True
    ) is True
    assert top_down_gate_bypass_allowed(
        boost_pct=0, ticket_ev=0.03, size=3, pure_price_arb=False
    ) is False
    assert top_down_gate_bypass_allowed(
        boost_pct=0, ticket_ev=0.029, size=3, pure_price_arb=True
    ) is False


def test_release_gate_stays_true_until_both_conditions_hold() -> None:
    assert release_gate(model_brier=0.26, market_brier=0.25, simulated_roi=0.10)[
        "PAPER_ONLY_GATE"
    ] is True
    assert release_gate(model_brier=0.24, market_brier=0.25, simulated_roi=0.0)[
        "PAPER_ONLY_GATE"
    ] is True
    assert release_gate(model_brier=0.25, market_brier=0.25, simulated_roi=0.01)[
        "PAPER_ONLY_GATE"
    ] is False
    assert release_gate(model_brier=None, market_brier=0.25, simulated_roi=0.1)[
        "PAPER_ONLY_GATE"
    ] is True


def test_paper_only_gate_config_is_true() -> None:
    payload = read_paper_gate_config(GATE_PATH)
    assert payload["PAPER_ONLY_GATE"] is True
    assert gate_is_enabled(GATE_PATH) is True
    assert PAPER_ONLY_GATE is True


def test_backtest_script_runs_and_reports_all_models(tmp_path: Path) -> None:
    gate_config = tmp_path / "paper_only_gate.json"
    json_out = tmp_path / "backtest.json"
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "backtest_calibration.py"),
            "--gate-config", str(gate_config),
            "--json-out", str(json_out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    output = completed.stdout
    for label in (
        "Old Model",
        "Blended Market-Anchored",
        "Naive Market No-Vig",
        "PAPER_ONLY_GATE",
        "MODEL-VS-CLOSE GAP AND TRUE EXECUTION-PRICE CLV",
        "Top-Down Only (w=1.0)",
        "model_vs_close_gap (pp)",
        "price_clv_pp",
        "SIMULATED 2-3 LEG PARLAY ROI",
    ):
        assert label in output
    payload = json.loads(json_out.read_text(encoding="utf-8"))
    assert payload["gate"]["PAPER_ONLY_GATE"] is True
    assert payload["metrics"]["new"]["brier"] is not None
    assert payload["metrics"]["market"]["brier"] is not None
    assert payload["metrics"]["top_down"]["brier"] == pytest.approx(
        payload["metrics"]["market"]["brier"]
    )
    assert "old_model_vs_close_gap_pp" in payload["clv"]
    assert "price_clv_pp" in payload["clv"]
    assert json.loads(gate_config.read_text(encoding="utf-8"))["PAPER_ONLY_GATE"] is True
