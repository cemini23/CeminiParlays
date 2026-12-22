"""Phase 1 diagnostic audit: 2026 calibration, Brier, and Week 15 postmortem.

Run ``python scripts/phase1_audit.py``. The script reads the saved cards, the
ESPN box-score cache, and the Week 15 desk files. It opens no socket.
"""

from __future__ import annotations

import csv
import math
from collections import defaultdict
from pathlib import Path

from ceminiparlays.environment import read_environment
from ceminiparlays.fair import p_over_line, resolve_family
from ceminiparlays.history import (
    CORE_CALIBRATION_MARKETS,
    GradedLeg,
    calibration_bins,
    grade_historical_legs,
    load_historical_cards,
    load_market_quotes,
    summarize_by_market,
    summarize_calibration,
    unique_graded_legs,
)
from ceminiparlays.io import DistRow, read_distributions
from ceminiparlays.names import fold_name, loose_name
from ceminiparlays.odds import american_to_decimal, devig_two_way
from ceminiparlays.slips import calibrated_probability

ROOT = Path(__file__).resolve().parents[1]
WEEK15 = ROOT / "config" / "week15"


def _fmt(value: float | None, digits: int = 4) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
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


def _per_week_table(graded: list[GradedLeg]) -> str:
    grouped: dict[tuple[int, str], list[GradedLeg]] = defaultdict(list)
    for item in graded:
        grouped[(item.leg.week, item.leg.slate_date)].append(item)
    rows: list[list[str]] = []
    for (week, date_text), items in sorted(grouped.items()):
        summary = summarize_calibration(items)
        unique_n = len(unique_graded_legs(items))
        rows.append(
            [
                f"W{week}",
                date_text,
                str(len(items)),
                str(unique_n),
                str(summary.n_graded),
                str(summary.n_model),
                _pct(summary.hit_rate if summary.n_graded else None),
                _fmt(summary.model_brier),
                str(summary.n_market),
                _fmt(summary.market_brier),
            ]
        )
    return _table(
        [
            "week",
            "date",
            "card rows",
            "unique legs",
            "graded",
            "model n",
            "hit rate",
            "model Brier",
            "market n",
            "market no-vig Brier",
        ],
        rows,
    )


def _per_market_table(graded: list[GradedLeg]) -> str:
    summaries = summarize_by_market(graded)
    ordered = [*CORE_CALIBRATION_MARKETS, "quarter_legacy", "other"]
    rows: list[list[str]] = []
    for market in ordered:
        summary = summaries.get(market)
        if summary is None:
            continue
        rows.append(
            [
                market,
                str(summary.n_graded),
                _pct(summary.hit_rate if summary.n_graded else None),
                str(summary.n_model),
                _fmt(summary.model_brier),
                str(summary.n_market),
                _fmt(summary.market_brier),
                _fmt(summary.model_log_loss),
                _fmt(summary.market_log_loss),
                _fmt(summary.model_ece),
            ]
        )
    return _table(
        [
            "market",
            "graded",
            "hit rate",
            "model n",
            "model Brier",
            "market n",
            "market Brier",
            "model logloss",
            "market logloss",
            "model ECE",
        ],
        rows,
    )


def _reliability_table(graded: list[GradedLeg]) -> str:
    unique_items = unique_graded_legs(graded)
    model_rows = [
        (float(item.leg.model_prob), float(item.outcome))
        for item in unique_items
        if item.outcome is not None and item.leg.model_prob is not None
    ]
    market_rows = [
        (float(item.market_prob), float(item.outcome))
        for item in unique_items
        if item.outcome is not None and item.market_prob is not None
    ]
    model_bins = calibration_bins(model_rows)
    market_bins = calibration_bins(market_rows)
    rows: list[list[str]] = []
    for model_bin, market_bin in zip(model_bins, market_bins, strict=True):
        label = (
            f"{model_bin.low:.2f}-{min(model_bin.high, 1.0):.2f}"
            if model_bin.low < 0.65
            else "0.65+"
        )
        gap = model_bin.mean_prob - model_bin.hit_rate if model_bin.n else None
        rows.append(
            [
                label,
                str(model_bin.n),
                _fmt(model_bin.mean_prob, 3) if model_bin.n else "n/a",
                _pct(model_bin.hit_rate) if model_bin.n else "n/a",
                f"{gap:+.3f}" if gap is not None else "n/a",
                _fmt(model_bin.brier) if model_bin.n else "n/a",
                _fmt(model_bin.log_loss) if model_bin.n else "n/a",
                str(market_bin.n),
                _fmt(market_bin.brier) if market_bin.n else "n/a",
            ]
        )
    return _table(
        [
            "model P bin",
            "n",
            "mean P",
            "actual hit",
            "gap (P-hit)",
            "Brier",
            "logloss",
            "market n",
            "market Brier",
        ],
        rows,
    )


def _paired_metrics(graded: list[GradedLeg]) -> tuple[int, float | None, float | None]:
    items = [
        item
        for item in unique_graded_legs(graded)
        if item.outcome is not None
        and item.leg.model_prob is not None
        and item.market_prob is not None
    ]
    if not items:
        return 0, None, None
    model_brier = sum(
        (float(item.leg.model_prob) - float(item.outcome)) ** 2 for item in items
    ) / len(items)
    market_brier = sum(
        (float(item.market_prob) - float(item.outcome)) ** 2 for item in items
    ) / len(items)
    return len(items), model_brier, market_brier


def _distribution_moments(dist: DistRow) -> tuple[float, float]:
    family = resolve_family(dist.stat_type, dist.family, dist.median)
    if family == "lognormal" and dist.median > 0:
        cv = max(dist.sigma / dist.median, 1e-9)
        t = (1.0 + math.sqrt(1.0 + 4.0 * cv * cv)) / 2.0
        mean = dist.median * math.sqrt(t)
        return mean, dist.sigma**2
    if family == "poisson":
        return dist.median, dist.median
    return dist.median, dist.sigma**2


def _week15_context() -> tuple[
    list[dict[str, str]],
    dict[tuple[str, str], DistRow],
    dict[str, dict[str, str]],
    object,
]:
    card = list(csv.DictReader((WEEK15 / "hardrock_card_2026-12-20.csv").open(encoding="utf-8")))
    dists = read_distributions(WEEK15 / "distributions_2026-12-20.csv")
    roster = {
        loose_name(row.get("player", "")): row
        for row in csv.DictReader((WEEK15 / "roster_2026-12-20.csv").open(encoding="utf-8"))
    }
    environment = read_environment(WEEK15 / "environment.csv")
    return card, dists, roster, environment


def _qb_by_team() -> dict[str, dict[str, str]]:
    rows = csv.DictReader((WEEK15 / "qb_starters_2026-12-20.csv").open(encoding="utf-8"))
    return {row["team"]: row for row in rows}


def _market_side_prob(over: int, under: int, side: str) -> tuple[float, int]:
    result = devig_two_way(over, under, method="power")
    return (result.p_over if side in {"more", "over"} else result.p_under), result.market_width_cents


def _week15_postmortem(graded: list[GradedLeg]) -> str:
    card, dists, roster, environment = _week15_context()
    qb = _qb_by_team()
    graded_by_key = {
        (
            fold_name(item.leg.player_name),
            item.leg.market,
            item.leg.side,
            "" if item.leg.line is None else f"{float(item.leg.line):g}",
        ): item
        for item in graded
        if item.leg.week == 15
    }
    sides_rows = list(
        csv.DictReader((WEEK15 / "hardrock_sides_2026-12-20.csv").open(encoding="utf-8"))
    )
    side_index: dict[tuple[str, str, str, str], dict[str, str]] = {}
    for row in sides_rows:
        side_token = str(row.get("side", "")).strip().lower()
        canonical = "over" if side_token in {"more", "over"} else "under"
        key = (
            fold_name(row.get("player_name", "")),
            row.get("stat_type", ""),
            canonical,
            f"{float(row.get('line') or 0):g}",
        )
        side_index.setdefault(key, row)

    rows: list[list[str]] = []
    for row in card:
        player = row["player_name"]
        key_player = fold_name(player)
        market = row.get("market") or row.get("stat_type")
        side_raw = row["side"]
        side = "over" if side_raw in {"more", "over"} else "under"
        line_text = f"{float(row['line']):g}" if row.get("line") else ""
        dist = dists.get((row["player_key"], market))
        if dist is None:
            continue
        family = resolve_family(market, dist.family, dist.median)
        fair = p_over_line(
            float(row["line"]) if row.get("line") else 0.5,
            dist.median,
            dist.sigma,
            family,
            market,
        )
        raw_p = fair.fair_p_over if side == "over" else fair.fair_p_under
        side_row = side_index.get((key_player, market, side, line_text))
        book_over = book_under = None
        market_p = None
        width = None
        if side_row:
            book_over = int(float(side_row["book_over"]))
            book_under = int(float(side_row["book_under"]))
            market_p, width = _market_side_prob(book_over, book_under, side)
        cal_p = calibrated_probability(raw_p, market_p, dist.games)
        mean, variance = _distribution_moments(dist)
        starter = qb.get(row["team"], {}).get("starter", "")
        backups = qb.get(row["team"], {}).get("backups_hard_exclude", "")
        backup_flag = "YES" if backups else ""
        position = roster.get(loose_name(player), {}).get("pos", "")
        graded_leg = graded_by_key.get((key_player, market, side, line_text))
        actual = "" if graded_leg is None or graded_leg.actual is None else f"{graded_leg.actual:g}"
        result = graded_leg.result if graded_leg is not None else "n/a"
        rows.append(
            [
                row["ticket_id"],
                player,
                f"{row['team']} {position}".strip(),
                f"{starter}{' [backup]' if backup_flag else ''}",
                f"{market} {side} {line_text}",
                f"{dist.median:g}/{dist.sigma:.1f}/{family}/{dist.games}g",
                f"{mean:.1f}/{variance:.1f}",
                _fmt(raw_p, 3),
                _fmt(cal_p, 3),
                _fmt(float(row.get("model_prob") or row.get("fair_p") or 0.0), 3),
                f"{book_over}/{book_under}" if book_over is not None else "n/a",
                _fmt(market_p, 3),
                f"{width}c" if width is not None else "n/a",
                actual,
                result,
            ]
        )
    card_table = _table(
        [
            "tik",
            "player",
            "team pos",
            "QB starter",
            "leg",
            "median/sigma/fam/games",
            "mean/var",
            "raw P",
            "cal P",
            "card P",
            "HR O/U",
            "mkt P",
            "width",
            "actual",
            "res",
        ],
        rows,
    )

    # The high-volume primary edges that were ignored or rejected.
    primary_legs = [
        ("Jonathan Taylor", "rush_yds", "more", 71.5),
        ("Blake Corum", "rush_yds", "more", 93.5),
        ("Sean Tucker", "rush_yds", "more", 67.5),
        ("Joe Burrow", "pass_yds", "more", 305.5),
        ("Jacory Croskey-Merritt", "rush_yds", "more", 62.5),
    ]
    primary_rows: list[list[str]] = []
    for player, market, side, line in primary_legs:
        key = fold_name(player)
        dist = dists.get((key, market))
        side_row = None
        for row in sides_rows:
            if (
                fold_name(row.get("player_name", "")) == key
                and row.get("stat_type") == market
                and row.get("side") == side
                and row.get("line")
                and abs(float(row["line"]) - line) < 1e-9
            ):
                side_row = row
                break
        if dist is None or side_row is None:
            continue
        family = resolve_family(market, dist.family, dist.median)
        fair = p_over_line(line, dist.median, dist.sigma, family, market)
        canonical_side = "over" if side in {"more", "over"} else "under"
        raw_p = fair.fair_p_over if canonical_side == "over" else fair.fair_p_under
        market_p, width = _market_side_prob(
            int(float(side_row["book_over"])),
            int(float(side_row["book_under"])),
            canonical_side,
        )
        cal_p = calibrated_probability(raw_p, market_p, dist.games)
        mean, variance = _distribution_moments(dist)
        primary_rows.append(
            [
                player,
                f"{market} {side} {line:g}",
                f"{dist.median:g}/{dist.sigma:.1f}/{family}/{dist.games}g",
                f"{mean:.1f}/{variance:.1f}",
                _fmt(raw_p, 3),
                _fmt(cal_p, 3),
                _fmt(market_p, 3),
                _fmt(cal_p - market_p, 3),
                f"{side_row['book_over']}/{side_row['book_under']}",
            ]
        )
    primary_table = _table(
        [
            "player",
            "leg",
            "median/sigma/fam/games",
            "mean/var",
            "raw P",
            "cal P",
            "mkt P",
            "edge",
            "HR O/U",
        ],
        primary_rows,
    )

    # Ticket-level counterfactual Brier from the six-ticket Week 15 card.
    tickets: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in card:
        tickets[row["ticket_id"]].append(row)
    ticket_rows: list[list[str]] = []
    model_terms: list[float] = []
    market_terms: list[float] = []
    for ticket_id, legs in tickets.items():
        model_joint = 1.0
        vig_joint = 1.0
        outcomes: list[int] = []
        for row in legs:
            model_joint *= float(row["model_prob"])
            odds = int(float(row["displayed_odds"]))
            vig_joint *= 1.0 / american_to_decimal(odds)
            line_text = f"{float(row['line']):g}" if row.get("line") else ""
            canonical_side = (
                "over" if row["side"] in {"more", "over"} else "under"
            )
            graded_leg = graded_by_key.get(
                (fold_name(row["player_name"]), row.get("market") or row.get("stat_type"), canonical_side, line_text)
            )
            outcomes.append(1 if graded_leg is not None and graded_leg.result == "win" else 0)
        won = 1 if all(outcomes) else 0
        model_term = (model_joint - won) ** 2
        market_term = (vig_joint - won) ** 2
        model_terms.append(model_term)
        market_terms.append(market_term)
        ticket_rows.append(
            [
                ticket_id,
                str(len(legs)),
                _fmt(model_joint, 4),
                _fmt(vig_joint, 4),
                str(won),
                _fmt(model_term, 4),
                _fmt(market_term, 4),
            ]
        )
    ticket_table = _table(
        ["ticket", "legs", "model joint", "market vig joint", "won", "model Brier", "market Brier"],
        ticket_rows,
    )
    ticket_mean_model = sum(model_terms) / len(model_terms)
    ticket_mean_market = sum(market_terms) / len(market_terms)
    cin_row = environment.get(("CIN", "CAR"))
    car_row = environment.get(("CAR", "CIN"))
    cin_total = 0.0
    if cin_row is not None and cin_row.implied_total is not None:
        cin_total += float(cin_row.implied_total)
    if car_row is not None and car_row.implied_total is not None:
        cin_total += float(car_row.implied_total)
    cin_note = (
        f"CIN@CAR environment: CIN implied {getattr(cin_row, 'implied_total', 'n/a')}, "
        f"CAR implied {getattr(car_row, 'implied_total', 'n/a')}, game total {cin_total:.2f}"
    )
    return "\n\n".join(
        [
            "WEEK 15 CARD LEG FEATURES (old model; raw = unshrunk distribution, "
            "cal = shrunk to market, card P = saved card model_prob)",
            card_table,
            "WEEK 15 PRIMARY EDGES THE OLD MODEL IGNORED OR REJECTED",
            primary_table,
            cin_note,
            "WEEK 15 TICKET BRIER (6 tickets)",
            ticket_table,
            f"Ticket Brier: model={ticket_mean_model:.4f} vs market vig-inclusive="
            f"{ticket_mean_market:.4f}",
        ]
    )


def main() -> int:
    legs = load_historical_cards()
    quotes = load_market_quotes()
    graded = grade_historical_legs(legs, quotes=quotes)
    unique_items = unique_graded_legs(graded)
    summary = summarize_calibration(graded)
    paired_n, paired_model, paired_market = _paired_metrics(graded)
    print("PHASE 1 — 2026 OUT-OF-SAMPLE CALIBRATION & BRIER AUDIT")
    print(f"cards={len(legs)} rows; unique={len(unique_items)}; "
          f"graded={summary.n_graded}; model={summary.n_model}; "
          f"market={summary.n_market}")
    print()
    print("A. COVERAGE BY WEEK")
    print(_per_week_table(graded))
    print()
    print("B. OVERALL CALIBRATION")
    overall_rows = [
        [
            "overall (all graded unique legs)",
            str(summary.n_graded),
            _pct(summary.hit_rate),
            str(summary.n_model),
            _fmt(summary.model_brier),
            _fmt(summary.model_log_loss),
            _fmt(summary.model_ece),
            str(summary.n_market),
            _fmt(summary.market_brier),
            _fmt(summary.market_log_loss),
            _fmt(summary.market_ece),
        ],
        [
            "paired subset (model + market)",
            str(paired_n),
            _pct(
                sum(1 for item in unique_graded_legs(graded)
                    if item.outcome == 1 and item.leg.model_prob is not None
                    and item.market_prob is not None) / paired_n
            ) if paired_n else "n/a",
            str(paired_n),
            _fmt(paired_model),
            "n/a",
            "n/a",
            str(paired_n),
            _fmt(paired_market),
            "n/a",
            "n/a",
        ],
    ]
    print(
        _table(
            ["slice", "graded", "hit", "model n", "model Brier", "logloss", "ECE",
             "market n", "market Brier", "logloss", "ECE"],
            overall_rows,
        )
    )
    print(f"Coin-flip Brier baseline = 0.2500; "
          f"model delta vs coin flip = "
          f"{summary.model_brier - 0.25:+.4f}" if summary.model_brier is not None else "")
    print()
    print("C. PER-MARKET CALIBRATION")
    print(_per_market_table(graded))
    print()
    print("D. RELIABILITY / CALIBRATION BINS (model deciles 0.45-0.50 .. 0.65+)")
    print(_reliability_table(graded))
    print()
    print(_week15_postmortem(graded))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
