"""Walk-forward out-of-sample calibration backtest and release gate.

The weight on the sharp market anchor is retuned on prior weeks only. The
current week is never used to choose its own weight.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Any, Iterable, Sequence

from ceminiparlays.history import (
    GradedLeg,
    brier_score,
    calibration_bins,
    expected_calibration_error,
    log_loss,
    unique_graded_legs,
)
from ceminiparlays.odds import american_to_decimal, american_to_implied
from ceminiparlays.pricing.composer import effective_decimal
from ceminiparlays.pricing.devig import (
    DEFAULT_BLEND_WEIGHT,
    OFF_MARKET_TOP_DOWN_BOOKS,
    PAPER_ONLY_GATE,
)

WEIGHT_GRID: tuple[float, ...] = tuple(round(0.50 + 0.05 * index, 2) for index in range(11))
MIN_TUNE_ROWS = 8
PAPER_GATE_PATH = Path(__file__).resolve().parents[2] / "config" / "paper_only_gate.json"
ROI_BOOSTS: tuple[float, ...] = (0.0, 30.0, 50.0)
TOP_DOWN_MIN_BOOST_EV = 0.08
TOP_DOWN_MIN_ARB_EV = 0.03
TOP_DOWN_MIN_BOOKS = 3
TOP_DOWN_MAX_WIDTH_CENTS = 30


@dataclass(frozen=True)
class WalkForwardForecast:
    leg: GradedLeg
    date: str
    week: int
    old_p: float
    new_p: float
    market_p: float
    weight: float
    n_books: int
    hardrock_off_market: bool
    outcome: int

    @property
    def odds(self) -> int | None:
        return self.leg.leg.odds

    @property
    def top_down_eligible(self) -> bool:
        """True when 3+ books and a <=30c two-way market back the consensus."""

        width = self.leg.market_width_cents
        return self.n_books >= TOP_DOWN_MIN_BOOKS and width is not None and width <= TOP_DOWN_MAX_WIDTH_CENTS


@dataclass(frozen=True)
class WalkForwardResult:
    forecasts: tuple[WalkForwardForecast, ...]
    weights: dict[str, float]
    tune_rows: dict[str, int]


def paired_legs(graded: Sequence[GradedLeg]) -> list[GradedLeg]:
    """Unique settled legs with both the old model P and a market no-vig P."""

    out: list[GradedLeg] = []
    for item in unique_graded_legs(list(graded)):
        if item.outcome is None:
            continue
        if item.leg.model_prob is None or item.market_prob is None:
            continue
        out.append(item)
    out.sort(key=lambda item: (item.leg.slate_date, item.leg.week, item.leg.player_name))
    return out


def _blend_weight_for(
    *,
    chosen_weight: float,
    n_books: int,
    hardrock_off_market: bool,
) -> float:
    if n_books >= OFF_MARKET_TOP_DOWN_BOOKS and hardrock_off_market:
        return 1.0
    return float(chosen_weight)


def _brier_at_weight(
    rows: Sequence[WalkForwardForecast | dict[str, Any]],
    weight: float,
) -> float:
    total = 0.0
    for row in rows:
        if isinstance(row, WalkForwardForecast):
            p_diy = row.old_p
            p_sharp = row.market_p
            books = row.n_books
            off_market = row.hardrock_off_market
            outcome = row.outcome
        else:
            p_diy = float(row["old_p"])
            p_sharp = float(row["market_p"])
            books = int(row["n_books"])
            off_market = bool(row["hardrock_off_market"])
            outcome = int(row["outcome"])
        w = _blend_weight_for(
            chosen_weight=weight, n_books=books, hardrock_off_market=off_market
        )
        p = w * p_sharp + (1.0 - w) * p_diy
        total += brier_score(p, outcome)
    return total / len(rows) if rows else float("nan")


def _choose_weight(prior: Sequence[WalkForwardForecast]) -> float:
    if len(prior) < MIN_TUNE_ROWS:
        return DEFAULT_BLEND_WEIGHT
    scored = [(_brier_at_weight(prior, w), abs(w - DEFAULT_BLEND_WEIGHT), w) for w in WEIGHT_GRID]
    scored.sort()
    return float(scored[0][2])


def walk_forward_forecasts(
    graded: Sequence[GradedLeg],
    *,
    weight_grid: Sequence[float] = WEIGHT_GRID,
    default_weight: float = DEFAULT_BLEND_WEIGHT,
    top_down_only: bool = False,
) -> WalkForwardResult:
    """Strict walk-forward OOS forecasts by slate date.

    ``top_down_only`` sets w = 1.0 for every leg and drops the DIY blend. The
    leg probability is the sharp market no-vig consensus, so Brier is anchored
    at market parity.
    """

    rows = paired_legs(graded)
    by_date: dict[str, list[GradedLeg]] = defaultdict(list)
    for item in rows:
        by_date[item.leg.slate_date].append(item)
    forecasts: list[WalkForwardForecast] = []
    weights: dict[str, float] = {}
    tune_rows: dict[str, int] = {}
    prior: list[WalkForwardForecast] = []
    for date_text in sorted(by_date):
        existing = list(prior)
        if top_down_only:
            chosen = 1.0
        elif len(existing) >= MIN_TUNE_ROWS:
            scored = []
            for weight in weight_grid:
                brier = _brier_at_weight(existing, weight)
                scored.append((brier, abs(weight - default_weight), weight))
            scored.sort()
            chosen = float(scored[0][2])
        else:
            chosen = float(default_weight)
        weights[date_text] = chosen
        tune_rows[date_text] = 0 if top_down_only else len(existing)
        for item in by_date[date_text]:
            if item.outcome is None:
                continue
            p_diy = float(item.leg.model_prob)  # type: ignore[arg-type]
            p_sharp = float(item.market_prob)  # type: ignore[arg-type]
            n_books = int(item.market_books)
            off_market = n_books >= 2 and not item.market_target_on_line
            if top_down_only:
                weight = 1.0
                new_p = p_sharp
            else:
                weight = _blend_weight_for(
                    chosen_weight=chosen, n_books=n_books, hardrock_off_market=off_market
                )
                new_p = weight * p_sharp + (1.0 - weight) * p_diy
            forecast = WalkForwardForecast(
                leg=item,
                date=date_text,
                week=item.leg.week,
                old_p=p_diy,
                new_p=new_p,
                market_p=p_sharp,
                weight=weight,
                n_books=n_books,
                hardrock_off_market=off_market,
                outcome=int(item.outcome),
            )
            forecasts.append(forecast)
            prior.append(forecast)
    return WalkForwardResult(
        forecasts=tuple(forecasts),
        weights=weights,
        tune_rows=tune_rows,
    )


def top_down_forecasts(graded: Sequence[GradedLeg]) -> WalkForwardResult:
    return walk_forward_forecasts(graded, top_down_only=True)


def _metrics(rows: Sequence[tuple[float, float]]) -> dict[str, Any]:
    n = len(rows)
    if not n:
        return {
            "n": 0,
            "brier": None,
            "log_loss": None,
            "ece": None,
            "hit_rate": None,
            "bins": [],
        }
    return {
        "n": n,
        "brier": sum(brier_score(p, y) for p, y in rows) / n,
        "log_loss": sum(log_loss(p, y) for p, y in rows) / n,
        "ece": expected_calibration_error(rows),
        "hit_rate": sum(y for _, y in rows) / n,
        "bins": calibration_bins(rows),
    }


def model_metrics(result: WalkForwardResult) -> dict[str, dict[str, Any]]:
    forecasts = result.forecasts
    return {
        "old": _metrics([(row.old_p, row.outcome) for row in forecasts]),
        "new": _metrics([(row.new_p, row.outcome) for row in forecasts]),
        "market": _metrics([(row.market_p, row.outcome) for row in forecasts]),
    }


def clv_summary(result: WalkForwardResult) -> dict[str, float | None]:
    """Separate model-vs-close gap from true execution-price CLV.

    ``model_vs_close_gap_pp`` is ``p_model - p_close_novig``. It measures
    overconfidence, not CLV. ``price_clv_pp`` is
    ``p_sharp_close_novig - p_hardrock_bet_implied`` and measures whether the
    execution price beat the closing sharp consensus.
    """

    forecasts = result.forecasts
    if not forecasts:
        return {
            "old_model_vs_close_gap_pp": None,
            "new_model_vs_close_gap_pp": None,
            "market_vs_close_gap_pp": 0.0,
            "price_clv_pp": None,
            "price_clv_cents": None,
            "avg_cents": None,
            "n_price": 0,
        }

    def mean(values: Iterable[float]) -> float | None:
        items = list(values)
        return sum(items) / len(items) if items else None

    price_pp: list[float] = []
    cents: list[float] = []
    for row in forecasts:
        odds = row.odds
        if odds is None:
            continue
        bet_implied = american_to_implied(int(odds))
        price_pp.append((row.market_p - bet_implied) * 100.0)
        close_decimal = 1.0 / row.market_p
        bet_decimal = american_to_decimal(int(odds))
        cents.append((close_decimal - bet_decimal) * 100.0)
    price_clv = mean(price_pp)
    avg_cents = mean(cents)
    return {
        "old_model_vs_close_gap_pp": mean(
            (row.old_p - row.market_p) * 100.0 for row in forecasts
        ),
        "new_model_vs_close_gap_pp": mean(
            (row.new_p - row.market_p) * 100.0 for row in forecasts
        ),
        "market_vs_close_gap_pp": 0.0,
        "price_clv_pp": price_clv,
        "price_clv_cents": avg_cents,
        "avg_cents": avg_cents,
        "n_price": len(price_pp),
    }


def _combo_decimal(legs: Sequence[WalkForwardForecast]) -> float | None:
    decimal = 1.0
    for row in legs:
        odds = row.odds
        if odds is None:
            return None
        decimal *= american_to_decimal(int(odds))
    return decimal


def _prob_for(row: WalkForwardForecast, model: str) -> float:
    if model == "old":
        return row.old_p
    if model == "new":
        return row.new_p
    return row.market_p


def simulate_parlay_roi(
    result: WalkForwardResult,
    *,
    model: str,
    boost_pcts: Sequence[float] = ROI_BOOSTS,
    sizes: Sequence[int] = (2, 3),
    top_per_size: int = 3,
) -> dict[float, dict[str, float | int | None]]:
    """Simulated realized ROI on selected 2-3 leg parlays per slate date."""

    by_date: dict[str, list[WalkForwardForecast]] = defaultdict(list)
    for row in result.forecasts:
        by_date[row.date].append(row)
    totals: dict[float, dict[str, float | int]] = {
        float(boost): {"n": 0, "wins": 0, "staked": 0.0, "profit": 0.0}
        for boost in boost_pcts
    }
    for date_text in sorted(by_date):
        rows = [row for row in by_date[date_text] if row.odds is not None]
        if len(rows) < 2:
            continue
        for size in sizes:
            if len(rows) < size:
                continue
            scored: list[tuple[float, float, tuple[WalkForwardForecast, ...]]] = []
            for combo in combinations(rows, size):
                players = [row.leg.leg.player_key for row in combo]
                if len(players) != len(set(players)):
                    continue
                decimal = _combo_decimal(combo)
                if decimal is None:
                    continue
                joint = math.prod(_prob_for(row, model) for row in combo)
                ev = joint * decimal - 1.0
                scored.append((ev, joint, combo))
            scored.sort(key=lambda item: (-item[0], -item[1]))
            for _ev, _joint, combo in scored[:top_per_size]:
                decimal = _combo_decimal(combo)
                if decimal is None:
                    continue
                won = all(row.outcome == 1 for row in combo)
                for boost in boost_pcts:
                    bucket = totals[float(boost)]
                    bucket["n"] = int(bucket["n"]) + 1
                    bucket["staked"] = float(bucket["staked"]) + 1.0
                    if won:
                        bucket["wins"] = int(bucket["wins"]) + 1
                        bucket["profit"] = float(bucket["profit"]) + (
                            effective_decimal(decimal, boost) - 1.0
                        )
                    else:
                        bucket["profit"] = float(bucket["profit"]) - 1.0
    out: dict[float, dict[str, float | int | None]] = {}
    for boost, bucket in totals.items():
        staked = float(bucket["staked"])
        out[boost] = {
            "n": int(bucket["n"]),
            "wins": int(bucket["wins"]),
            "staked": staked,
            "profit": float(bucket["profit"]),
            "roi": (float(bucket["profit"]) / staked) if staked > 0 else None,
        }
    return out


def release_gate(
    *,
    model_brier: float | None,
    market_brier: float | None,
    simulated_roi: float | None,
) -> dict[str, Any]:
    """``PAPER_ONLY_GATE`` stays true until both release conditions hold."""

    if model_brier is None or market_brier is None or simulated_roi is None:
        passed = False
    else:
        passed = bool(model_brier <= market_brier and simulated_roi > 0.0)
    return {
        "PAPER_ONLY_GATE": not passed,
        "release_gate_passed": passed,
        "model_brier": model_brier,
        "market_novig_brier": market_brier,
        "simulated_roi": simulated_roi,
        "rule": (
            "PAPER_ONLY_GATE stays true until out-of-sample model_brier <= "
            "market_novig_brier AND simulated ROI > 0%"
        ),
    }


def top_down_gate_bypass_allowed(
    *,
    boost_pct: float,
    ticket_ev: float,
    size: int,
    pure_price_arb: bool,
    min_boost_ev: float = TOP_DOWN_MIN_BOOST_EV,
    min_arb_ev: float = TOP_DOWN_MIN_ARB_EV,
) -> bool:
    """Whether top-down mode may bypass PAPER_ONLY_GATE for one ticket.

    Boosted tickets need a 2-3 leg parlay and sharp-consensus boosted EV at
    least +8.0%. Unboosted tickets need a 2-3 leg pure Hard Rock price arb
    with at least +3.0% EV strictly against w = 1.0 sharp consensus.
    """

    if size not in {2, 3}:
        return False
    if boost_pct > 0.0:
        return float(ticket_ev) + 1e-12 >= float(min_boost_ev)
    return bool(pure_price_arb) and float(ticket_ev) + 1e-12 >= float(min_arb_ev)


def write_paper_gate_config(
    payload: dict[str, Any], path: Path = PAPER_GATE_PATH
) -> Path:
    resolved = Path(path)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return resolved


def read_paper_gate_config(path: Path = PAPER_GATE_PATH) -> dict[str, Any]:
    resolved = Path(path)
    if not resolved.is_file():
        return {"PAPER_ONLY_GATE": PAPER_ONLY_GATE}
    return json.loads(resolved.read_text(encoding="utf-8"))


def gate_is_enabled(path: Path = PAPER_GATE_PATH) -> bool:
    payload = read_paper_gate_config(path)
    return bool(payload.get("PAPER_ONLY_GATE", PAPER_ONLY_GATE))
