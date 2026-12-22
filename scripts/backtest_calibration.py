"""Walk-forward out-of-sample calibration backtest for the 2026 cards.

Run ``python scripts/backtest_calibration.py``. It reads the saved cards and
the ESPN box-score cache. No socket is opened. It prints Old Model vs New
Market-Anchored Model vs Naive Market No-Vig on Brier, ECE, CLV, and simulated
2-3 leg parlay ROI (unboosted and with 30%/50% boosts), then enforces the
``PAPER_ONLY_GATE`` config flag.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ceminiparlays.backtest import (
    PAPER_GATE_PATH,
    WEIGHT_GRID,
    clv_summary,
    model_metrics,
    release_gate,
    simulate_parlay_roi,
    top_down_forecasts,
    walk_forward_forecasts,
    write_paper_gate_config,
)
from ceminiparlays.history import (
    grade_historical_legs,
    load_historical_cards,
    load_market_quotes,
)

ROOT = Path(__file__).resolve().parents[1]


def _fmt(value: float | None, digits: int = 4) -> str:
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def _pct(value: float | None, digits: int = 1) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.{digits}f}%"


def _table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    line = " | ".join(header.ljust(widths[index]) for index, header in enumerate(headers))
    sep = "-+-".join("-" * width for width in widths)
    body = [
        " | ".join(str(cell).ljust(widths[index]) for index, cell in enumerate(row))
        for row in rows
    ]
    return "\n".join([line, sep, *body])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gate-config", type=Path, default=PAPER_GATE_PATH)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument(
        "--top-down-only",
        action="store_true",
        help="Also evaluate the pure top-down w=1.0 model (reported in every run).",
    )
    args = parser.parse_args(argv)

    legs = load_historical_cards(ROOT)
    quotes = load_market_quotes(ROOT)
    graded = grade_historical_legs(legs, quotes=quotes)
    result = walk_forward_forecasts(graded)
    td_result = top_down_forecasts(graded)
    metrics = model_metrics(result)
    td_raw = model_metrics(td_result)
    td_metrics = td_raw["new"]
    td_clv = clv_summary(td_result)
    clv = clv_summary(result)
    roi = {
        "old": simulate_parlay_roi(result, model="old"),
        "new": simulate_parlay_roi(result, model="new"),
        "top_down": simulate_parlay_roi(td_result, model="new"),
        "market": simulate_parlay_roi(result, model="market"),
    }
    if args.top_down_only:
        print("MODE top-down-only selected: w = 1.0, zero DIY blend")

    print("PHASE 4 — WALK-FORWARD OUT-OF-SAMPLE BACKTEST")
    print(
        f"cards loaded Weeks 1-15; paired settled legs with old model + sharp market "
        f"quotes={len(result.forecasts)}; dates={len(result.weights)}; "
        f"weight grid={WEIGHT_GRID[0]:.2f}-{WEIGHT_GRID[-1]:.2f}"
    )
    print(
        "Top-down-only sets w = 1.0 for every leg (Power/Shin sharp consensus, "
        "no DIY blend); Brier is anchored at market parity."
    )
    print()
    print("A. WALK-FORWARD WEIGHTS (chosen on prior weeks only)")
    weight_rows: list[list[str]] = []
    from collections import Counter

    by_date = Counter(row.date for row in result.forecasts)
    week_by_date = {}
    for row in result.forecasts:
        week_by_date.setdefault(row.date, row.week)
    for date_text in sorted(result.weights):
        weight_rows.append(
            [
                f"W{week_by_date.get(date_text, 0)}",
                date_text,
                str(by_date.get(date_text, 0)),
                f"{result.weights[date_text]:.2f}",
                str(result.tune_rows[date_text]),
            ]
        )
    print(_table(["week", "slate date", "legs", "OOS weight w", "prior tune rows"], weight_rows))
    print()
    print("B. PER-LEG BRIER / LOG LOSS / ECE")
    metric_rows: list[list[str]] = []
    for label, item in (
        ("Old Model", metrics["old"]),
        ("Blended Market-Anchored (w tuned)", metrics["new"]),
        ("Top-Down Only (w=1.0)", td_metrics),
        ("Naive Market No-Vig", metrics["market"]),
    ):
        delta_coin = (
            item["brier"] - 0.25 if item["brier"] is not None else None
        )
        metric_rows.append(
            [
                label,
                str(item["n"]),
                _fmt(item["brier"]),
                f"{delta_coin:+.4f}" if delta_coin is not None else "n/a",
                _fmt(item["log_loss"]),
                _fmt(item["ece"]),
                _pct(item["hit_rate"]),
            ]
        )
    print(
        _table(
            ["model", "n", "Brier", "vs coin flip 0.25", "log loss", "ECE", "hit rate"],
            metric_rows,
        )
    )
    print()
    print("C. CALIBRATION BINS BY MODEL")
    bin_rows: list[list[str]] = []
    old_bins = metrics["old"]["bins"]
    new_bins = metrics["new"]["bins"]
    top_down_bins = td_metrics["bins"]
    market_bins = metrics["market"]["bins"]
    for old_bin, new_bin, td_bin, market_bin in zip(
        old_bins, new_bins, top_down_bins, market_bins, strict=True
    ):
        label = (
            f"{old_bin.low:.2f}-{min(old_bin.high, 1.0):.2f}"
            if old_bin.low < 0.65
            else "0.65+"
        )
        bin_rows.append(
            [
                label,
                f"{old_bin.n}/{new_bin.n}/{td_bin.n}/{market_bin.n}",
                _fmt(old_bin.mean_prob, 3) if old_bin.n else "n/a",
                _pct(old_bin.hit_rate) if old_bin.n else "n/a",
                _fmt(old_bin.brier) if old_bin.n else "n/a",
                _fmt(new_bin.brier) if new_bin.n else "n/a",
                _fmt(td_bin.brier) if td_bin.n else "n/a",
                _fmt(market_bin.brier) if market_bin.n else "n/a",
            ]
        )
    print(
        _table(
            [
                "P bin",
                "n old/blend/td/mkt",
                "mean P",
                "hit",
                "old Brier",
                "blended Brier",
                "top-down Brier",
                "mkt Brier",
            ],
            bin_rows,
        )
    )
    print()
    print("D. MODEL-VS-CLOSE GAP AND TRUE EXECUTION-PRICE CLV")
    print(
        "model_vs_close_gap = p_model - p_sharp_close_novig (overconfidence gap, not CLV); "
        "price_clv_pp = p_sharp_close_novig - p_hardrock_bet_implied"
    )
    clv_rows = [
        [
            "Old Model",
            _fmt(clv["old_model_vs_close_gap_pp"], 2),
            _fmt(clv["price_clv_pp"], 2),
            _fmt(clv["price_clv_cents"], 2),
            str(clv["n_price"]),
        ],
        [
            "Blended Market-Anchored (w tuned)",
            _fmt(clv["new_model_vs_close_gap_pp"], 2),
            _fmt(clv["price_clv_pp"], 2),
            _fmt(clv["price_clv_cents"], 2),
            str(clv["n_price"]),
        ],
        [
            "Top-Down Only (w=1.0)",
            _fmt(td_clv["new_model_vs_close_gap_pp"], 2),
            _fmt(td_clv["price_clv_pp"], 2),
            _fmt(td_clv["price_clv_cents"], 2),
            str(td_clv["n_price"]),
        ],
        [
            "Naive Market No-Vig",
            "0.00",
            _fmt(clv["price_clv_pp"], 2),
            _fmt(clv["price_clv_cents"], 2),
            str(clv["n_price"]),
        ],
    ]
    print(
        _table(
            [
                "model",
                "model_vs_close_gap (pp)",
                "price_clv_pp",
                "price_clv_cents",
                "n",
            ],
            clv_rows,
        )
    )
    print()
    print("E. SIMULATED 2-3 LEG PARLAY ROI (unboosted, +30% boost, +50% boost)")
    roi_rows: list[list[str]] = []
    for model, label in (
        ("old", "Old Model"),
        ("new", "Blended Market-Anchored"),
        ("top_down", "Top-Down Only (w=1.0)"),
        ("market", "Naive Market No-Vig"),
    ):
        for boost in (0.0, 30.0, 50.0):
            item = roi[model][boost]
            roi_rows.append(
                [
                    label,
                    f"{boost:.0f}%",
                    str(item["n"]),
                    str(item["wins"]),
                    _fmt(float(item["profit"]), 2),
                    _pct(item["roi"]),
                ]
            )
    print(
        _table(
            ["model", "boost", "tickets", "wins", "profit (u)", "ROI"],
            roi_rows,
        )
    )
    print()
    print("F. BINARY CHECKS")
    new_metrics = metrics["new"]
    old_metrics = metrics["old"]
    market_metrics = metrics["market"]
    new_roi = roi["new"][0.0]["roi"]
    print(f"- old Brier <= 0.2500: {old_metrics['brier'] is not None and old_metrics['brier'] <= 0.25}")
    print(
        f"- blended Brier <= 0.2500: "
        f"{new_metrics['brier'] is not None and new_metrics['brier'] <= 0.25}"
    )
    print(
        f"- blended Brier <= market no-vig Brier: "
        f"{new_metrics['brier'] is not None and market_metrics['brier'] is not None and new_metrics['brier'] <= market_metrics['brier']}"
    )
    print(f"- blended simulated ROI > 0%: {new_roi is not None and new_roi > 0.0}")
    print(
        f"- top-down Brier == market no-vig Brier: "
        f"{td_metrics['brier'] is not None and market_metrics['brier'] is not None and abs(td_metrics['brier'] - market_metrics['brier']) <= 1e-12} "
        f"({_fmt(td_metrics['brier'])})"
    )
    td_roi = roi["top_down"][0.0]["roi"]
    print(f"- top-down simulated ROI > 0%: {td_roi is not None and td_roi > 0.0}")
    gate = release_gate(
        model_brier=new_metrics["brier"],
        market_brier=market_metrics["brier"],
        simulated_roi=new_roi,
    )
    print()
    print(
        "PAPER_ONLY_GATE = "
        f"{'true' if gate['PAPER_ONLY_GATE'] else 'false'} "
        f"(release_gate_passed={gate['release_gate_passed']})"
    )
    write_paper_gate_config(gate, args.gate_config)
    if args.json_out is not None:
        payload = {
            "weights": result.weights,
            "tune_rows": result.tune_rows,
            "top_down_weights": td_result.weights,
            "metrics": {
                "old": {k: v for k, v in metrics["old"].items() if k != "bins"},
                "new": {k: v for k, v in metrics["new"].items() if k != "bins"},
                "top_down": {k: v for k, v in td_metrics.items() if k != "bins"},
                "market": {k: v for k, v in metrics["market"].items() if k != "bins"},
            },
            "clv": clv,
            "top_down_clv": td_clv,
            "roi": {
                model: {f"{boost:g}": data for boost, data in by_boost.items()}
                for model, by_boost in roi.items()
            },
            "gate": gate,
        }
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
