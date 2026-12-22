"""Market-anchored de-vig, consensus, blending, and circuit-breaker tests."""

from __future__ import annotations

import pytest

from ceminiparlays.odds import devig_two_way
from ceminiparlays.pricing.devig import (
    TOP_DOWN_MAX_WIDTH_CENTS,
    TOP_DOWN_MIN_BOOKS,
    BookQuote,
    PricingConfig,
    SHARP_BOOKS,
    TARGET_BOOK,
    blend_market_anchor,
    consensus_probability,
    consensus_sharp_novig,
    devig_three_way,
    devig_two_way_multi,
    ingest_odds_api_events,
    load_qb_backup_teams,
    multiplicative_devig,
    parse_scheme_md,
    power_devig,
    price_leg,
    probit_devig,
    quotes_for_line,
    scheme_edge_for,
    shin_devig,
)


def _quotes(line: float = 30.5, books: tuple[str, ...] = ("pinnacle", "draftkings", "fanduel")):
    return [
        BookQuote(
            book=book,
            odds_over=-110,
            odds_under=-110,
            line=line,
            is_sharp=book in SHARP_BOOKS,
            is_target=book == TARGET_BOOK,
            player="Test Player",
            market="rec_yds",
        )
        for book in books
    ]


def test_power_shin_probit_all_sum_to_one_and_differ_from_naive() -> None:
    for over, under in ((-115, -105), (-200, 170), (-400, 300), (120, -140)):
        results = devig_three_way(over, under)
        for method, result in results.items():
            assert result.method == method
            assert 0.0 < result.p_over < 1.0
            assert 0.0 < result.p_under < 1.0
            assert result.p_over + result.p_under == pytest.approx(1.0, abs=1e-9)
        assert power_devig(over, under).p_over + power_devig(over, under).p_under == pytest.approx(1.0)
        assert shin_devig(over, under).p_over + shin_devig(over, under).p_under == pytest.approx(1.0)
        assert probit_devig(over, under).p_over + probit_devig(over, under).p_under == pytest.approx(1.0)
        assert devig_two_way_multi(over, under, "shin").method == "shin"
        assert devig_two_way_multi(over, under, "probit").method == "probit"
    # Heavy favorite: Shin/Probit do not collapse to the naive proportional price.
    naive = multiplicative_devig(-200, 170)
    assert shin_devig(-200, 170).p_over != pytest.approx(naive.p_over)
    assert probit_devig(-200, 170).p_over != pytest.approx(naive.p_over)
    # Existing odds.devig_two_way accepts the new methods too.
    assert devig_two_way(-200, 170, method="probit").p_over == pytest.approx(
        probit_devig(-200, 170).p_over
    )


def test_consensus_excludes_target_and_records_books_and_width() -> None:
    quotes = [
        BookQuote("hardrock", -125, -105, 30.5, is_target=True),
        BookQuote("pinnacle", -120, -100, 30.5, is_sharp=True),
        BookQuote("draftkings", -115, -105, 30.5, is_sharp=True),
        BookQuote("fanduel", -110, -110, 30.5, is_sharp=True),
        BookQuote("betrivers", -120, -100, 30.5),
    ]
    consensus = consensus_probability(quotes, line=30.5, method="dual")
    assert consensus is not None
    assert consensus.n_sharp_books == 3
    assert consensus.books == ("pinnacle", "draftkings", "fanduel")
    assert "hardrock" not in consensus.books
    assert consensus.width_cents <= 35
    assert consensus.p_over + consensus.p_under == pytest.approx(1.0)
    sharp_only = consensus_sharp_novig(quotes, line=30.5)
    assert sharp_only is not None and sharp_only.n_sharp_books == 3
    # A different line has no consensus at that line.
    assert consensus_probability(quotes, line=29.5) is None
    # Target on a different line leaves the consensus at the sharp line.
    off = [*_quotes(30.5), BookQuote("hardrock", -110, -110, 31.5, is_target=True)]
    assert consensus_probability(off, line=30.5).n_sharp_books == 3


def test_blend_default_and_top_down_when_off_market() -> None:
    p, weight = blend_market_anchor(0.70, 0.50)
    assert weight == pytest.approx(0.85)
    assert p == pytest.approx(0.85 * 0.50 + 0.15 * 0.70)
    p2, weight2 = blend_market_anchor(0.70, 0.50, n_books=3, hardrock_off_market=True)
    assert weight2 == 1.0
    assert p2 == pytest.approx(0.50)
    _, weight3 = blend_market_anchor(0.70, 0.50, n_books=2, hardrock_off_market=True)
    assert weight3 == pytest.approx(0.85)


def test_price_leg_rejects_wide_market_and_few_books() -> None:
    wide = [BookQuote("pinnacle", -155, 115, 30.5, is_sharp=True),
            BookQuote("draftkings", -155, 115, 30.5, is_sharp=True),
            BookQuote("hardrock", -110, -110, 30.5, is_target=True)]
    decision = price_leg(p_diy=0.5, target_odds=-110, quotes=wide, side="over",
                         line=30.5, market="rec_yds", position="WR", role="WR1")
    assert "WIDE_MARKET" in decision.reasons
    assert decision.approved is False
    few = [BookQuote("pinnacle", -110, -110, 30.5, is_sharp=True),
           BookQuote("hardrock", -110, -110, 30.5, is_target=True)]
    decision = price_leg(p_diy=0.52, target_odds=-110, quotes=few, side="over",
                         line=30.5, market="rec_yds", position="WR", role="WR1")
    assert "INSUFFICIENT_SHARP_BOOKS" in decision.reasons


def test_price_leg_disagreement_and_implausible_ev_breakers() -> None:
    quotes = _quotes()
    disagree = price_leg(p_diy=0.80, target_odds=-110, quotes=quotes, side="over",
                         line=30.5, market="rec_yds", position="WR", role="WR1")
    assert "MODEL_DISAGREEMENT" in disagree.reasons
    assert disagree.approved is False
    # Verified breaking injury news may carry the flag without the hard reject.
    injury = price_leg(p_diy=0.80, target_odds=-110, quotes=quotes, side="over",
                       line=30.5, market="rec_yds", position="WR", role="WR1",
                       breaking_injury_news=True)
    assert "MODEL_DISAGREEMENT_INJURY_NEWS" in injury.flags
    assert "MODEL_DISAGREEMENT" not in injury.reasons

    # Sharp fair 0.5 and a target price of +150 is a 25% claimed edge.
    ev_quotes = [
        BookQuote("pinnacle", -110, -110, 30.5, is_sharp=True),
        BookQuote("draftkings", -110, -110, 30.5, is_sharp=True),
        BookQuote("hardrock", 150, -180, 30.5, is_target=True),
    ]
    ev_decision = price_leg(p_diy=0.50, target_odds=150, quotes=ev_quotes, side="over",
                            line=30.5, market="rec_yds", position="WR", role="WR1")
    assert ev_decision.ev == pytest.approx(0.25)
    assert "IMPLAUSIBLE_EV" in ev_decision.reasons


def test_price_leg_backup_qb_veto_and_thin_role_filter() -> None:
    quotes = _quotes()
    veto = price_leg(p_diy=0.53, target_odds=-110, quotes=quotes, side="over",
                     line=30.5, market="rec_yds", position="WR", role="WR1",
                     qb_is_backup=True)
    assert "BACKUP_QB_WR_TE_OVER_VETO" in veto.reasons
    assert veto.approved is False
    under = price_leg(p_diy=0.53, target_odds=-110, quotes=quotes, side="under",
                      line=30.5, market="rec_yds", position="WR", role="WR1",
                      qb_is_backup=True)
    assert "BACKUP_QB_WR_TE_OVER_VETO" not in under.reasons

    thin = price_leg(p_diy=0.55, target_odds=-110, quotes=_quotes(line=12.5), side="over",
                     line=12.5, market="rec_yds", position="WR", role="WR4")
    assert "THIN_ROLE_LOW_LINE_TRAP" in thin.reasons
    # A pure top-down price arb across 3 sharp books is the exception.
    arb_quotes = [
        BookQuote("pinnacle", -130, 105, 12.5, is_sharp=True),
        BookQuote("draftkings", -130, 105, 12.5, is_sharp=True),
        BookQuote("fanduel", -130, 105, 12.5, is_sharp=True),
        BookQuote("hardrock", -110, -110, 12.5, is_target=True),
    ]
    arb = price_leg(p_diy=0.55, target_odds=-110, quotes=arb_quotes, side="over",
                    line=12.5, market="rec_yds", position="WR", role="WR4")
    assert arb.price_arb is True
    assert "THIN_ROLE_LOW_LINE_TRAP" not in arb.reasons
    assert arb.approved is True


def test_scheme_edge_is_bounded_and_primary_only() -> None:
    base_quotes = _quotes()
    primary = price_leg(p_diy=0.54, target_odds=-110, quotes=base_quotes, side="over",
                        line=30.5, market="rec_yds", position="WR", role="WR1",
                        scheme_edge=0.25)
    plain = price_leg(p_diy=0.54, target_odds=-110, quotes=base_quotes, side="over",
                      line=30.5, market="rec_yds", position="WR", role="WR1")
    assert primary.scheme_shift == pytest.approx(0.02)
    assert primary.p_final - plain.p_final == pytest.approx(0.02)
    backup = price_leg(p_diy=0.54, target_odds=-110, quotes=base_quotes, side="over",
                       line=30.5, market="rec_yds", position="WR", role="WR4",
                       scheme_edge=0.02)
    assert backup.scheme_shift == 0.0
    assert "SCHEME_EDGE_IGNORED_NON_PRIMARY" in backup.flags


def test_quarter_props_stay_banned() -> None:
    decision = price_leg(p_diy=0.5, target_odds=-110, quotes=_quotes(), side="over",
                         line=0.5, market="receptions_q4", position="RB", role="RB1")
    assert "BANNED_QUARTER_PROP" in decision.reasons
    assert decision.approved is False


def test_ingest_multi_book_alternates_and_blocks_quarter_props() -> None:
    event = {
        "id": "evt-1",
        "home_team": "Houston Texans",
        "away_team": "Jacksonville Jaguars",
        "bookmakers": [
            {
                "key": "pinnacle",
                "markets": [
                    {
                        "key": "player_reception_yds",
                        "outcomes": [
                            {"description": "Jakobi Meyers", "name": "Over", "point": 30.5, "price": -115},
                            {"description": "Jakobi Meyers", "name": "Under", "point": 30.5, "price": -105},
                        ],
                    },
                    {
                        "key": "player_reception_yds_alternate",
                        "outcomes": [
                            {"description": "Jakobi Meyers", "name": "Over", "point": 40.5, "price": 130},
                            {"description": "Jakobi Meyers", "name": "Under", "point": 40.5, "price": -155},
                        ],
                    },
                    {
                        "key": "player_receptions_q4",
                        "outcomes": [
                            {"description": "Jakobi Meyers", "name": "Over", "point": 0.5, "price": 120},
                            {"description": "Jakobi Meyers", "name": "Under", "point": 0.5, "price": -145},
                        ],
                    },
                ],
            },
            {
                "key": "draftkings",
                "markets": [
                    {
                        "key": "player_reception_yds",
                        "outcomes": [
                            {"description": "Jakobi Meyers", "name": "Over", "point": 30.5, "price": -110},
                            {"description": "Jakobi Meyers", "name": "Under", "point": 30.5, "price": -110},
                        ],
                    },
                    {
                        "key": "player_anytime_td",
                        "outcomes": [
                            {"description": "Travis Etienne Jr.", "name": "Yes", "price": 140},
                        ],
                    },
                ],
            },
            {
                "key": "hardrockbet_fl",
                "markets": [
                    {
                        "key": "player_reception_yds",
                        "outcomes": [
                            {"description": "Jakobi Meyers", "name": "Over", "point": 30.5, "price": -115},
                            {"description": "Jakobi Meyers", "name": "Under", "point": 30.5, "price": -115},
                        ],
                    }
                ],
            },
        ],
    }
    skipped: list[str] = []
    quotes = ingest_odds_api_events([event], skipped=skipped)
    assert any("BANNED_QUARTER_PROP player_receptions_q4" in note for note in skipped)
    assert len(quotes) == 5
    main_line = quotes_for_line(quotes, player_key="jakobi_meyers", market="rec_yds", line=30.5)
    assert {q.book for q in main_line} == {"pinnacle", "draftkings", "hardrock"}
    assert next(q for q in main_line if q.book == "hardrock").is_target is True
    assert next(q for q in main_line if q.book == "pinnacle").is_sharp is True
    alt = quotes_for_line(quotes, player_key="jakobi_meyers", market="rec_yds", line=40.5)
    assert alt and alt[0].alternate is True
    assert all(q.market != "receptions_q4" for q in quotes)
    td = next(q for q in quotes if q.market == "anytime_td")
    assert td.odds_yes == 140


def test_scheme_md_parser_and_qb_backup_loader(tmp_path) -> None:
    leans = parse_scheme_md(
        "1. Lean **BAL rush_yds (Henry)** — market family rush_yds — [CONFIRMED]\n"
        "2. Lean **BUF pass_yds** — [TENTATIVE]\n"
    )
    assert leans[0].confirmed is True and leans[0].shift == pytest.approx(0.02)
    assert leans[1].confirmed is False and leans[1].shift == pytest.approx(0.01)
    assert scheme_edge_for(leans, player_name="Derrick Henry", market="rush_yds", side="over") == pytest.approx(0.02)
    path = tmp_path / "qb.csv"
    path.write_text(
        "team,starter,status,backups_hard_exclude\n"
        "JAX,Quinn Ewers,CONFIRMED,Trevor Lawrence (Out)\n"
        "BUF,Josh Allen,CONFIRMED,\n",
        encoding="utf-8",
    )
    backups = load_qb_backup_teams(path)
    assert backups["JAX"] is True
    assert backups["BUF"] is False


def test_top_down_only_uses_w_one_and_requires_three_books_and_30c_width() -> None:
    quotes = [
        BookQuote("pinnacle", -110, -110, 30.5, is_sharp=True),
        BookQuote("draftkings", -110, -110, 30.5, is_sharp=True),
        BookQuote("fanduel", -110, -110, 30.5, is_sharp=True),
        BookQuote("hardrock", -110, -110, 30.5, is_target=True),
    ]
    config = PricingConfig(top_down_only=True, devig_method="power_shin")
    decision = price_leg(
        p_diy=0.95,
        target_odds=150,
        quotes=quotes,
        side="over",
        line=30.5,
        market="rec_yds",
        position="WR",
        role="WR1",
        config=config,
    )
    assert decision.weight == 1.0
    assert decision.p_final == pytest.approx(decision.p_sharp_novig)
    assert decision.top_down_only is True
    assert decision.approved is True
    assert "MODEL_DISAGREEMENT" not in decision.reasons
    assert "IMPLAUSIBLE_EV" not in decision.reasons
    assert "DIY_DISAGREEMENT_IGNORED_TOP_DOWN" in decision.flags
    assert TOP_DOWN_MIN_BOOKS == 3
    assert TOP_DOWN_MAX_WIDTH_CENTS == 30

    two_books = quotes[1:]
    rejected = price_leg(
        p_diy=0.5,
        target_odds=-110,
        quotes=two_books,
        side="over",
        line=30.5,
        market="rec_yds",
        position="WR",
        role="WR1",
        config=config,
    )
    assert "TOP_DOWN_REQUIRES_3_BOOKS" in rejected.reasons

    wide = [
        BookQuote("pinnacle", -135, -100, 30.5, is_sharp=True),
        BookQuote("draftkings", -135, -100, 30.5, is_sharp=True),
        BookQuote("fanduel", -135, -100, 30.5, is_sharp=True),
        BookQuote("hardrock", -110, -110, 30.5, is_target=True),
    ]
    width_rejected = price_leg(
        p_diy=0.5,
        target_odds=-110,
        quotes=wide,
        side="over",
        line=30.5,
        market="rec_yds",
        position="WR",
        role="WR1",
        config=config,
    )
    assert "TOP_DOWN_WIDTH_OVER_30" in width_rejected.reasons


def test_power_shin_consensus_method() -> None:
    quotes = [
        BookQuote("pinnacle", -200, 170, 30.5, is_sharp=True),
        BookQuote("draftkings", -200, 170, 30.5, is_sharp=True),
        BookQuote("fanduel", -200, 170, 30.5, is_sharp=True),
    ]
    result = consensus_probability(quotes, method="power_shin", line=30.5)
    assert result is not None
    assert result.method == "power_shin"
    assert result.p_over == pytest.approx((result.p_power + result.p_shin) / 2.0)
