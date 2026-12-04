"""Week 12 post-mortem: +EV gate, cross-venue conflicts, voids, cashout, market."""

import csv
from pathlib import Path

import pytest

from ceminiparlays.cli import build_parser, main
from ceminiparlays.grade import grade_ledger, reduced_ticket_american
from ceminiparlays.odds import american_to_decimal
from ceminiparlays.resources import REPO_ROOT
from ceminiparlays.slip_logger import log_slip, parse_leg_text, write_ledger_from_entered
from ceminiparlays.venue_cards import (
    DEFAULT_MIN_LEG_EDGE,
    DEFAULT_MIN_TICKET_EV,
    CardLeg,
    CardTicket,
    build_dual_card,
    build_hardrock_card,
    build_underdog_card,
)


def _ticket(
    ticket_id: str,
    venue: str,
    stake: float,
    ticket_ev: float,
    specs: list[tuple[str, str, str, float]],
) -> CardTicket:
    legs = tuple(
        CardLeg(player, market, side, edge, venue)
        for player, market, side, edge in specs
    )
    return CardTicket(ticket_id, venue, stake, ticket_ev, legs)


def _pair(player: str, market: str, side: str, edge: float) -> tuple[str, str, str, float]:
    return (player, market, side, edge)


def test_builder_leaves_negative_ev_budget_unspent() -> None:
    """A short +EV pool does not get padded with a negative ticket."""

    other = _pair("Other Back", "rush_yds", "over", 0.01)
    hardrock = [
        _ticket(
            "HR12S-5",
            "hardrock",
            5,
            -0.0498,
            [_pair("A", "rec_yds", "over", 0.01), other],
        ),
        _ticket(
            "HR12S-6",
            "hardrock",
            5,
            -0.0692,
            [_pair("B", "receptions", "under", 0.01), other],
        ),
        _ticket(
            "HR-FLOOR",
            "hardrock",
            5,
            0.02,
            [_pair("C", "rec_yds", "over", 0.01), other],
        ),
        _ticket(
            "HR-NEG-LEG",
            "hardrock",
            5,
            0.10,
            [_pair("D", "rec_yds", "over", -0.01), other],
        ),
        _ticket(
            "HR-OK",
            "hardrock",
            5,
            0.08,
            [_pair("E", "rec_yds", "over", 0.0), other],
        ),
    ]
    underdog = [
        _ticket(
            "UD-NEG",
            "underdog",
            5,
            -0.04,
            [_pair("F", "rec_yds", "over", 0.02), other],
        )
    ]
    hardrock_fill = build_hardrock_card(hardrock, budget_usd=20)
    underdog_fill = build_underdog_card(underdog, budget_usd=10)
    assert [ticket.ticket_id for ticket in hardrock_fill.tickets] == ["HR-OK"]
    assert hardrock_fill.unused_usd == 15
    assert underdog_fill.tickets == ()
    assert underdog_fill.unused_usd == 10
    assert all(ticket.ticket_ev > DEFAULT_MIN_TICKET_EV for ticket in hardrock_fill.tickets)
    card = build_dual_card(
        [*hardrock, *underdog],
        hardrock_budget=20,
        underdog_budget=10,
    )
    assert "UNUSED_BUDGET_USD hardrock=15.00 underdog=10.00" in card.markdown
    assert "HR12S-5" not in card.markdown
    assert "HR12S-6" not in card.markdown
    assert DEFAULT_MIN_LEG_EDGE == 0.0


def test_receptions_under_versus_rec_yds_over_warns_and_can_block() -> None:
    stevenson_under = _pair("Rhamondre Stevenson", "receptions", "under", 0.01)
    stevenson_over = _pair("Rhamondre Stevenson", "rec_yds", "over", 0.03)
    other = _pair("Joe Mixon", "rush_yds", "over", 0.02)
    hardrock = _ticket("HR12S-6", "hardrock", 5, 0.04, [stevenson_under, other])
    underdog = _ticket("UD12S-2P-3", "underdog", 6, 0.08, [stevenson_over, other])
    warned = build_dual_card(
        [hardrock, underdog],
        hardrock_budget=10,
        underdog_budget=10,
    )
    line = (
        "CROSS_VENUE_CONFLICT Rhamondre Stevenson "
        "hardrock HR12S-6 receptions under "
        "vs underdog UD12S-2P-3 rec_yds over"
    )
    assert line in warned.markdown
    assert warned.conflicts[0].line() == line
    assert [ticket.ticket_id for ticket in warned.hardrock.tickets] == ["HR12S-6"]
    blocked = build_dual_card(
        [hardrock, underdog],
        hardrock_budget=10,
        underdog_budget=10,
        block_conflicts=True,
    )
    assert blocked.hardrock.tickets == ()
    assert blocked.hardrock.unused_usd == 10
    assert [ticket.ticket_id for ticket in blocked.underdog.tickets] == ["UD12S-2P-3"]
    assert line in blocked.markdown
    tied = build_dual_card(
        [
            _ticket("HR-TIE", "hardrock", 5, 0.05, [stevenson_under, other]),
            _ticket("UD-TIE", "underdog", 6, 0.05, [stevenson_over, other]),
        ],
        hardrock_budget=10,
        underdog_budget=10,
        block_conflicts=True,
    )
    assert [ticket.ticket_id for ticket in tied.hardrock.tickets] == ["HR-TIE"]
    assert tied.underdog.tickets == ()
    assert tied.underdog.unused_usd == 10


def test_venue_card_cli_prints_the_conflict(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "candidates.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "venue",
                "ticket_id",
                "stake_usd",
                "ticket_ev",
                "player",
                "market",
                "side",
                "edge",
            ],
        )
        writer.writeheader()
        writer.writerows(
            [
                {
                    "venue": "hardrock",
                    "ticket_id": "HR12S-6",
                    "stake_usd": "5",
                    "ticket_ev": "0.04",
                    "player": "Rhamondre Stevenson",
                    "market": "receptions",
                    "side": "under",
                    "edge": "0.01",
                },
                {
                    "venue": "hardrock",
                    "ticket_id": "HR12S-6",
                    "stake_usd": "5",
                    "ticket_ev": "0.04",
                    "player": "Joe Mixon",
                    "market": "rush_yds",
                    "side": "over",
                    "edge": "0.02",
                },
                {
                    "venue": "underdog",
                    "ticket_id": "UD12S-2P-3",
                    "stake_usd": "6",
                    "ticket_ev": "0.08",
                    "player": "Rhamondre Stevenson",
                    "market": "rec_yds",
                    "side": "over",
                    "edge": "0.03",
                },
                {
                    "venue": "underdog",
                    "ticket_id": "UD12S-2P-3",
                    "stake_usd": "6",
                    "ticket_ev": "0.08",
                    "player": "Joe Mixon",
                    "market": "rush_yds",
                    "side": "over",
                    "edge": "0.02",
                },
            ]
        )
    out = tmp_path / "card.md"
    code = main(
        [
            "venue-card",
            "--candidates",
            str(path),
            "--hardrock-budget",
            "10",
            "--underdog-budget",
            "10",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    text = capsys.readouterr().out
    assert "CROSS_VENUE_CONFLICT Rhamondre Stevenson" in text
    assert "receptions under" in text
    assert "rec_yds over" in text
    assert "UNUSED_BUDGET_USD hardrock=5.00 underdog=4.00" in text
    assert "CROSS_VENUE_CONFLICT" in out.read_text(encoding="utf-8")
    defaults = build_parser().parse_args(
        [
            "venue-card",
            "--candidates",
            str(path),
            "--hardrock-budget",
            "1",
            "--underdog-budget",
            "1",
        ]
    )
    assert defaults.min_ticket_ev == DEFAULT_MIN_TICKET_EV == 0.02
    assert defaults.min_leg_edge == DEFAULT_MIN_LEG_EDGE == 0.0
    assert defaults.block_cross_venue_conflicts is False
    log_defaults = build_parser().parse_args(
        ["log-slip", "--leg", "A|rec_yds|over|1|-110|1"]
    )
    assert log_defaults.archive_dir == REPO_ROOT / "parlays-recap"


def _grade_text(tmp_path: Path, body: str):
    path = tmp_path / "ledger.csv"
    path.write_text(body, encoding="utf-8")
    return grade_ledger(path)


def test_six_leg_void_reprices_to_plus_1059(tmp_path: Path) -> None:
    prices = [-175, -165, -170, -115, -125, -165]
    labels = ["HIT", "HIT", "HIT", "VOID", "HIT", "HIT"]
    assert reduced_ticket_american(prices, labels) == 1059
    summary = _grade_text(
        tmp_path,
        "ticket_id,platform,mode,n_legs,sides,lines,actuals,stake,multiplier,"
        "leg_status,leg_odds\n"
        "HR12S-COMBO,hardrock,standard,6,"
        "over|over|over|over|over|over,"
        "10.5|10.5|10.5|5.5|10.5|10.5,"
        "20|20|20|5.5|20|20,"
        "5,9.9,"
        "HIT|HIT|HIT|VOID|HIT|HIT,"
        "-175|-165|-170|-115|-125|-165\n",
    )
    product = 1.0
    for price, label in zip(prices, labels, strict=True):
        if label != "VOID":
            product *= american_to_decimal(price)
    assert summary.n_slips == 1
    assert summary.hold_tickets == []
    assert summary.pnl == pytest.approx(5 * (product - 1))
    assert abs(summary.pnl - 44.5) > 1


def test_two_leg_void_reduces_to_the_remaining_american(tmp_path: Path) -> None:
    assert reduced_ticket_american([-175, -125], ["VOID", "HIT"]) == -125
    summary = _grade_text(
        tmp_path,
        "ticket_id,platform,mode,n_legs,sides,lines,actuals,stake,"
        "leg_status,leg_odds\n"
        "HR-2,hardrock,standard,2,over|under,10.5|8.5,20|4,10,"
        "VOID|HIT,-175|-125\n",
    )
    assert summary.n_slips == 1
    assert summary.hold_tickets == []
    assert summary.pnl == pytest.approx(8.0)


def test_all_void_legs_refund_the_stake(tmp_path: Path) -> None:
    summary = _grade_text(
        tmp_path,
        "ticket_id,platform,mode,n_legs,sides,lines,actuals,stake,"
        "leg_status,leg_odds\n"
        "HR-VOID,hardrock,standard,2,over|under,10.5|8.5,10.5|8.5,10,"
        "VOID|VOID,-175|-125\n",
    )
    assert summary.n_slips == 1
    assert summary.hold_tickets == []
    assert summary.pnl == 0.0


def test_cashout_pnl_ignores_pending_legs(tmp_path: Path) -> None:
    summary = _grade_text(
        tmp_path,
        "ticket_id,platform,mode,n_legs,sides,lines,actuals,stake,leg_status,"
        "ticket_status_override,cashout_amount_usd\n"
        "HR-CASH,hardrock,standard,2,over|over,10.5|20.5,pending|pending,10,"
        "PENDING|PENDING,CASHOUT,6.50\n",
    )
    assert summary.n_slips == 1
    assert summary.hold_tickets == []
    assert summary.pnl == pytest.approx(-3.50)
    with pytest.raises(ValueError, match="CASHOUT needs cashout_amount_usd"):
        _grade_text(
            tmp_path,
            "ticket_id,platform,mode,n_legs,sides,lines,actuals,stake,leg_status,"
            "ticket_status_override,cashout_amount_usd\n"
            "HR-CASH,hardrock,standard,2,over|over,10.5|20.5,pending|pending,10,"
            "PENDING|PENDING,CASHOUT,\n",
        )


def test_underdog_markets_round_trip_through_log_slip_and_grade(tmp_path: Path) -> None:
    legs = [
        parse_leg_text("Player A|rec_yds|over|40.5|-110|2", "UD-MKT"),
        parse_leg_text("Player B|rush_yds|over|50.5|-110|2", "UD-MKT"),
        parse_leg_text("Player C|receptions|over|4.5|-110|2", "UD-MKT"),
    ]
    out = tmp_path / "out"
    card, entered, _synced = log_slip(
        legs,
        slate_date="2026-12-06",
        out_dir=out,
        platform="underdog",
        sync_roots=[],
    )
    assert card.name == "underdog_card_2026-12-06.csv"
    with card.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert [row["market"] for row in rows] == ["rec_yds", "rush_yds", "receptions"]
    assert [row["stat_type"] for row in rows] == ["rec_yds", "rush_yds", "receptions"]
    ledger = write_ledger_from_entered(entered, tmp_path / "ledger.csv", platform="underdog")
    summary = grade_ledger(ledger)
    assert summary.n_slips == 1
    assert summary.markets == ["rec_yds|rush_yds|receptions"]
    assert summary.pnl == pytest.approx(2 * (6.5 - 1))


def test_underdog_archive_does_not_replace_the_hardrock_card(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    hardrock = out / "hardrock_card_2026-11-29.csv"
    hardrock.write_text("HARDROCK_KEEP\n", encoding="utf-8")
    (out / "card_2026-11-29.md").write_text("# keep\n", encoding="utf-8")
    legs = [parse_leg_text("Rhamondre Stevenson|rec_yds|over|13.5|-110|5", "UD12S-2P-3")]
    archive = tmp_path / "recap"
    log_slip(
        legs,
        slate_date="2026-11-29",
        out_dir=out,
        platform="underdog",
        archive_dir=archive,
        sync_roots=[],
    )
    assert hardrock.read_text(encoding="utf-8") == "HARDROCK_KEEP\n"
    copied = archive / "2026-11-29"
    assert (copied / "hardrock_card_2026-11-29.csv").read_text(encoding="utf-8") == (
        "HARDROCK_KEEP\n"
    )
    underdog = (copied / "underdog_card_2026-11-29.csv").read_text(encoding="utf-8")
    assert "HARDROCK_KEEP" not in underdog
    assert "rec_yds" in underdog
    assert (copied / "card_2026-11-29.md").read_text(encoding="utf-8") == "# keep\n"
    assert (out / "underdog_card_2026-11-29.csv").is_file()


def test_t90_inactive_warns_and_still_logs(tmp_path: Path) -> None:
    active = tmp_path / "active.csv"
    active.write_text("player\nJosh Allen\n", encoding="utf-8")
    warnings: list[str] = []
    legs = [
        parse_leg_text("Josh Allen|receptions|over|4.5|-110|5"),
        parse_leg_text("Rhamondre Stevenson|receptions|under|2.5|-110|5"),
    ]
    card, _entered, _synced = log_slip(
        legs,
        slate_date="2026-11-29",
        out_dir=tmp_path / "out",
        active_list=active,
        warnings=warnings,
        sync_roots=[],
    )
    assert card.is_file()
    assert warnings == [
        "T90_INACTIVE Rhamondre Stevenson is missing from the official active list"
    ]
