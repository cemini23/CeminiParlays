"""Promo-optimized composer: boost math, leg ceilings, NO_BET, subsets."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from ceminiparlays.cli import main
from ceminiparlays.compose import (
    compose_tickets,
    effective_decimal,
    is_strict_subset,
    select_tickets,
    validate_leg_count,
    validate_no_subset_tickets,
)
from ceminiparlays.pricing.composer import (
    TicketSubsetError,
    boosted_profit,
    boosted_return,
    find_subset_tickets,
    optimize_boosted_ticket,
)
from ceminiparlays.slips import EvaluatedLeg
from ceminiparlays.io import LineRow


def _candidate(
    name: str,
    *,
    odds: int = -110,
    sharp: float = 0.56,
    p_final: float | None = None,
    market: str = "rec_yds",
    side: str = "over",
    line: float = 20.5,
    approved: bool = True,
    n_sharp_books: int = 3,
    width_cents: int = 0,
):
    return {
        "player_name": name,
        "player_key": name.lower().replace(" ", "_"),
        "market": market,
        "side": side,
        "line": line,
        "odds": odds,
        "p_sharp_novig": sharp,
        "p_final": sharp if p_final is None else p_final,
        "approved": approved,
        "n_sharp_books": n_sharp_books,
        "width_cents": width_cents,
    }


def test_profit_boost_applies_to_net_profit_only() -> None:
    assert effective_decimal(2.0, 50.0) == pytest.approx(2.5)
    assert boosted_return(10.0, 2.0, 50.0) == pytest.approx(25.0)
    assert boosted_profit(10.0, 2.0, 50.0) == pytest.approx(15.0)
    assert boosted_return(5.0, 3.0, 30.0) == pytest.approx(5.0 * (1.0 + 2.0 * 1.3))
    assert effective_decimal(2.0, 0.0) == pytest.approx(2.0)


def test_boost_optimizer_uses_low_vig_window_and_highest_sharp_probability() -> None:
    candidates = [
        _candidate("A", odds=-110, sharp=0.60),
        _candidate("B", odds=-105, sharp=0.58, market="rush_yds"),
        _candidate("C", odds=110, sharp=0.55, market="receptions"),
        _candidate("Heavy", odds=-150, sharp=0.75, market="pass_yds"),  # out of window
        _candidate("Plus", odds=130, sharp=0.62, market="anytime_td"),  # out of window
    ]
    ticket = optimize_boosted_ticket(candidates, boost_pct=30.0, stake=10.0, max_boost_stake=5.0)
    assert ticket is not None
    assert ticket.size in (2, 3)
    players = {leg["player_name"] for leg in ticket.legs}
    assert "Heavy" not in players and "Plus" not in players
    assert ticket.stake == pytest.approx(5.0)
    assert ticket.boost_pct == 30.0
    assert ticket.ev == pytest.approx(ticket.joint_prob * ticket.effective_decimal - 1.0)
    assert ticket.effective_decimal > ticket.decimal_odds
    assert ticket.boosted_return == pytest.approx(ticket.stake * ticket.effective_decimal)


def test_non_boosted_requires_three_percent_sharp_ev_or_no_bet() -> None:
    strong = [
        _candidate("A", sharp=0.57, market="rec_yds"),
        _candidate("B", sharp=0.57, market="rush_yds"),
        _candidate("C", sharp=0.57, market="receptions"),
    ]
    result = select_tickets(strong, n_tickets=6, boost_pct=0.0)
    assert result.decision == "BET"
    assert result.tickets
    assert all(ticket.ev >= 0.03 for ticket in result.tickets)

    weak = [_candidate(name, sharp=0.45, market=market) for name, market in (
        ("A", "rec_yds"), ("B", "rush_yds"), ("C", "receptions")
    )]
    no_bet = select_tickets(weak, n_tickets=6, boost_pct=0.0)
    assert no_bet.decision == "NO_BET"
    assert no_bet.no_bet is True
    assert "NO_BET / PASS" in str(no_bet)
    assert no_bet.tickets == ()
    paper = select_tickets(weak, n_tickets=6, boost_pct=0.0, allow_paper_fill=True)
    assert paper.decision == "PAPER_FILL"
    assert paper.paper is True
    assert paper.tickets
    assert all(ticket.ev < 0.0 for ticket in paper.tickets)


def test_hard_leg_count_ceiling_for_core_and_lotto() -> None:
    four = [_candidate(f"P{i}", market=f"m{i}") for i in range(4)]
    five = [_candidate(f"P{i}", market=f"m{i}") for i in range(5)]
    validate_leg_count(four[:2], tier="core")
    validate_leg_count(four[:3], tier="core")
    with pytest.raises(ValueError, match="2-3 legs"):
        validate_leg_count(four[:1], tier="core")
    with pytest.raises(ValueError, match="2-3 legs"):
        validate_leg_count(four, tier="core")
    validate_leg_count(four, tier="lotto")
    with pytest.raises(ValueError, match="at most 4 legs"):
        validate_leg_count(five, tier="lotto")
    with pytest.raises(ValueError, match="at most 4 legs"):
        select_tickets(four, n_tickets=1, sizes=(5,))
    assert optimize_boosted_ticket(four, boost_pct=30, sizes=(5,)) is None


def test_strict_subset_tickets_are_forbidden() -> None:
    a = _candidate("A", sharp=0.60)
    b = _candidate("B", sharp=0.60, market="rush_yds")
    c = _candidate("C", sharp=0.60, market="receptions")
    two = (a, b)
    three = (a, b, c)
    assert is_strict_subset(two, three) is True
    assert is_strict_subset(three, two) is False
    assert find_subset_tickets([two, three]) == [(0, 1)]
    with pytest.raises(TicketSubsetError):
        validate_no_subset_tickets([two, three])
    result = select_tickets([a, b, c], n_tickets=6, boost_pct=0.0)
    assert result.tickets
    validate_no_subset_tickets(result.tickets)


def test_max_leg_exposure_blocks_shared_leg_overlap() -> None:
    legs = [
        _candidate("A", sharp=0.60),
        _candidate("B", sharp=0.60, market="rush_yds"),
        _candidate("C", sharp=0.60, market="receptions"),
    ]
    # With stake 5 and a cap of 5, only one ticket may carry each leg.
    result = select_tickets(legs, n_tickets=6, boost_pct=0.0, stake=5.0, max_leg_exposure=5.0)
    assert len(result.tickets) == 1
    # Raise the cap and multiple overlapping tickets become possible.
    loose = select_tickets(legs, n_tickets=6, boost_pct=0.0, stake=5.0, max_leg_exposure=100.0)
    assert len(loose.tickets) >= 1


def _test_leg(
    name: str, key: str, team: str, opp: str, stat: str, *, edge: float, line: float
) -> EvaluatedLeg:
    row = LineRow(
        slate_id="s", platform="hardrock", player_name=name, player_key=key,
        team=team, opponent=opp, stat_type=stat, line=line, side="more",
        line_type="standard", captured_at="", displayed_multiplier=None,
        injury_status="", book_over=-110, book_under=None, leg_odds=-110,
    )
    return EvaluatedLeg(
        line=row, fair_p=0.6, implied_p=0.5, edge=0.1, source="book",
        family="normal", median=line, warn="", prop_edge=edge,
    )


def test_compose_tickets_forbids_subset_single_inside_double() -> None:
    allen = _test_leg("Allen", "josh_allen", "BUF", "MIA", "pass_yds", edge=0.30, line=249.5)
    barkley = _test_leg("Barkley", "saquon_barkley", "PHI", "ATL", "rush_yds", edge=0.20, line=14.5)
    hill = _test_leg("Hill", "tyreek_hill", "KC", "LV", "rec_yds", edge=0.05, line=40.5)
    tickets = compose_tickets(
        [allen, barkley, hill],
        n_tickets=2,
        sizes=[2, 1],
        min_odds=None,
        max_odds=None,
        markets=None,
        environment=None,
    )
    assert all(len(ticket) >= 1 for ticket in tickets)
    validate_no_subset_tickets(tickets)


def _write_lines(path: Path, rows: list[dict[str, str]]) -> None:
    fields = [
        "slate_id", "platform", "player_name", "player_key", "team", "opp",
        "stat_type", "line", "side", "line_type", "captured_at", "injury_status",
        "book_over", "book_under", "leg_odds", "slip_odds", "slip_multiplier",
        "ticket_id", "fair_p", "contract_price", "ref_p", "ref_book_over",
        "ref_book_under",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})


def _anchor_rows(fair_p: str) -> list[dict[str, str]]:
    data = [
        ("Josh Allen", "josh_allen", "BUF", "MIA", "pass_yds", "245.5"),
        ("Saquon Barkley", "saquon_barkley", "PHI", "ATL", "rush_yds", "85.5"),
        ("CeeDee Lamb", "ceedee_lamb", "DAL", "NYG", "rec_yds", "45.5"),
    ]
    rows = []
    for name, key, team, opp, market, line in data:
        for platform in ("hardrock", "pinnacle", "draftkings", "fanduel"):
            rows.append(
                {
                    "slate_id": "2026-12-20",
                    "platform": platform,
                    "player_name": name,
                    "player_key": key,
                    "team": team,
                    "opp": opp,
                    "stat_type": market,
                    "line": line,
                    "side": "more",
                    "line_type": "standard",
                    "book_over": "-110",
                    "book_under": "-110",
                    "leg_odds": "-110",
                    "fair_p": fair_p,
                }
            )
    return rows


def test_cli_boost_flags_write_canonical_card_and_boosted_ticket(tmp_path: Path, capsys) -> None:
    lines = tmp_path / "lines.csv"
    _write_lines(lines, _anchor_rows("0.57"))
    out = tmp_path / "out"
    code = main(
        [
            "compose",
            "--lines", str(lines),
            "--boost-pct", "30",
            "--max-boost-stake", "5",
            "--n-tickets", "1",
            "--no-roster",
            "--no-strict",
            "--no-live-strict",
            "--slate-date", "2026-12-20",
            "--out-dir", str(out),
        ]
    )
    captured = capsys.readouterr().out
    assert code == 0
    assert "BOOST_TICKET" in captured
    assert "BOOSTED_TICKET" in captured
    card = out / "hardrock_card_2026-12-20.csv"
    assert card.is_file()
    with card.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    assert reader.fieldnames is not None
    assert "market" in reader.fieldnames
    assert "stat_type" not in reader.fieldnames
    assert "ticket_model_prob" in reader.fieldnames
    assert rows and all(row["side"] in {"over", "under"} for row in rows)
    assert rows[0]["ticket_model_prob"] != ""


def test_cli_no_bet_discipline_and_paper_opt_in(tmp_path: Path, capsys) -> None:
    lines = tmp_path / "lines.csv"
    _write_lines(lines, _anchor_rows("0.45"))
    out = tmp_path / "out"
    code = main(
        [
            "compose",
            "--lines", str(lines),
            "--boost-pct", "0",
            "--n-tickets", "6",
            "--no-roster",
            "--no-strict",
            "--no-live-strict",
            "--slate-date", "2026-12-20",
            "--out-dir", str(out),
        ]
    )
    captured = capsys.readouterr().out
    assert code == 0
    assert "NO_BET / PASS" in captured
    assert "SHARP_CONSENSUS_BET" not in captured
    paper_out = tmp_path / "paper"
    paper_code = main(
        [
            "compose",
            "--lines", str(lines),
            "--boost-pct", "0",
            "--n-tickets", "2",
            "--paper-test",
            "--no-roster",
            "--no-strict",
            "--no-live-strict",
            "--slate-date", "2026-12-20",
            "--out-dir", str(paper_out),
        ]
    )
    assert paper_code == 0
    assert "PAPER_FILL" in capsys.readouterr().out


def test_top_down_boost_threshold_eight_percent_and_paper_gate() -> None:
    # -115, p=0.50: a 30% boost on 2 legs is about +6.1% EV -> below +8%.
    low = [_candidate(f"P{i}", odds=-115, sharp=0.50, market=market) for i, market in enumerate(
        ("rec_yds", "rush_yds", "receptions")
    )]
    no_bet = select_tickets(
        low, n_tickets=1, boost_pct=30.0, top_down_only=True, sizes=(2, 3)
    )
    assert no_bet.decision == "NO_BET"
    # A 50% boost clears +8% on the same legs.
    boosted = select_tickets(
        low, n_tickets=1, boost_pct=50.0, top_down_only=True, sizes=(2, 3)
    )
    assert boosted.decision == "BET"
    assert boosted.tickets[0].ev >= 0.08

    # Unboosted top-down needs pure price arbs >= +3%.
    arb = [
        _candidate("A", odds=-110, sharp=0.58, market="rec_yds"),
        _candidate("B", odds=-110, sharp=0.58, market="rush_yds"),
        _candidate("C", odds=-110, sharp=0.58, market="receptions"),
    ]
    for leg in arb:
        leg["price_arb"] = True
    result = select_tickets(arb, n_tickets=1, boost_pct=0.0, top_down_only=True)
    assert result.decision == "BET"
    assert all(ticket.ev >= 0.03 for ticket in result.tickets)
    not_arb = [dict(leg, price_arb=False) for leg in arb]
    assert select_tickets(
        not_arb, n_tickets=1, boost_pct=0.0, top_down_only=True
    ).decision == "NO_BET"


def test_cli_top_down_boost_bypass_and_blended_gate_enforcement(
    tmp_path: Path, capsys
) -> None:
    lines = tmp_path / "lines.csv"
    _write_lines(lines, _anchor_rows("0.50"))
    td_out = tmp_path / "td"
    td_code = main(
        [
            "compose",
            "--lines", str(lines),
            "--top-down-only",
            "--boost-pct", "30",
            "--max-boost-stake", "5",
            "--n-tickets", "1",
            "--no-roster",
            "--no-strict",
            "--slate-date", "2026-12-20",
            "--out-dir", str(td_out),
        ]
    )
    td_cap = capsys.readouterr().out
    assert td_code == 0
    assert "mode=top_down_only" in td_cap
    assert "TOP_DOWN_GATE_BYPASS" in td_cap
    with (td_out / "hardrock_card_2026-12-20.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows and all(row["paper"] == "false" for row in rows)

    blended_out = tmp_path / "blended"
    blended_code = main(
        [
            "compose",
            "--lines", str(lines),
            "--boost-pct", "30",
            "--max-boost-stake", "5",
            "--n-tickets", "1",
            "--no-roster",
            "--no-strict",
            "--slate-date", "2026-12-20",
            "--out-dir", str(blended_out),
        ]
    )
    blended_cap = capsys.readouterr().out
    assert blended_code == 0
    assert "PAPER_ONLY_GATE true" in blended_cap
    with (blended_out / "hardrock_card_2026-12-20.csv").open(
        newline="", encoding="utf-8"
    ) as handle:
        blended_rows = list(csv.DictReader(handle))
    assert blended_rows and all(row["paper"] == "true" for row in blended_rows)
