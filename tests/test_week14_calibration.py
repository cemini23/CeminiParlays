"""Week 14 calibration guards: live markets, yardage law, role quarantine."""

from __future__ import annotations

import csv
from pathlib import Path

from ceminiparlays.cli import main
from ceminiparlays.compose import live_market_allowed
from ceminiparlays.fair import choose_family, p_over_line
from ceminiparlays.io import DistRow, LineRow, write_csv
from ceminiparlays.slate_inputs import means_from_plays
from ceminiparlays.slips import (
    STALE_ROLE_WARN,
    calibrated_probability,
    evaluate_legs,
)
from ceminiparlays.week14_card import (
    LEDGER_FIELDS,
    CardLeg,
    CardTicket,
    ledger_rows,
    prelock_legs,
)


def _line(
    name: str,
    team: str,
    opp: str,
    *,
    stat: str,
    line: float,
    side: str = "more",
    book_over: int = -110,
    book_under: int = -110,
) -> LineRow:
    return LineRow(
        slate_id="s",
        platform="hardrock",
        player_name=name,
        player_key=name.lower().replace(" ", "_"),
        team=team,
        opponent=opp,
        stat_type=stat,
        line=line,
        side=side,
        line_type="standard",
        captured_at="",
        displayed_multiplier=None,
        injury_status="",
        book_over=book_over,
        book_under=book_under,
    )


def _dist(stat: str, median: float, sigma: float, games: int, family: str) -> DistRow:
    return DistRow(
        player_key="p",
        player_name="Player",
        stat_type=stat,
        median=median,
        sigma=sigma,
        family=family,
        games=games,
    )


def test_live_market_exclusion_is_independent_of_live_strict() -> None:
    assert live_market_allowed("receptions_q4", paper=False) is False
    assert live_market_allowed("receptions_q4", paper=True) is False
    assert (
        live_market_allowed(
            "receptions_q4", paper=False, allow_q4_receptions=True
        )
        is False
    )
    assert live_market_allowed("rec_yds", paper=False) is True


def test_compose_no_live_strict_still_drops_receptions_q4(tmp_path: Path, capsys) -> None:
    lines = tmp_path / "lines.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,book_over,book_under,leg_odds,fair_p\n"
        "s,hardrock,Full Pass,full_pass,BUF,MIA,pass_yds,249.5,more,standard,"
        "-110,-110,-110,\n"
        "s,hardrock,Full Rush,full_rush,PHI,ATL,rush_yds,80.5,more,standard,"
        "-110,-110,-110,\n"
        "s,hardrock,Late Catch,late_catch,MIA,LV,receptions_q4,0.5,more,standard,"
        "-110,-110,-110,\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "live"
    code = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--n-tickets",
            "1",
            "--no-roster",
            "--no-strict",
            "--no-live-strict",
            "--out-dir",
            str(out_dir),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "live-market-excluded (receptions_q4)" in out
    payload = (out_dir / "prelock.json").read_text(encoding="utf-8")
    assert "receptions_q4" not in payload
    assert "pass_yds" in payload and "rush_yds" in payload


def test_yardage_family_is_never_poisson() -> None:
    assert choose_family("rec_yds", 2.0) == "lognormal"
    assert choose_family("pass_yds", 1.0) == "lognormal"
    assert choose_family("rush_yds", 0.5) == "lognormal"
    assert choose_family("rush_yds_q4", 0.5) == "lognormal"
    # Count markets keep their count law.
    assert choose_family("receptions", 5.0) == "poisson"
    assert choose_family("pass_tds", 1.8) == "poisson"


def test_yardage_under_never_saturates_at_one() -> None:
    result = p_over_line(line=10.5, median=2.0, sigma=0.0, stat_type="rec_yds")
    assert result.family == "lognormal"
    assert 0.0 < result.fair_p_under < 1.0
    assert result.fair_p_under < 0.9999
    assert result.fair_p_over > 0.0


def test_cached_poisson_family_is_overridden_for_yardage() -> None:
    lines = [_line("Deion Burks", "IND", "PHI", stat="rec_yds", line=10.5, side="less")]
    dists = {("deion_burks", "rec_yds"): _dist("rec_yds", 2.0, 0.0, 9, "poisson")}
    live, excluded = evaluate_legs(lines, dists, implied_p=0.5)
    # The stale line is quarantined, and it is never priced as a Poisson 1.0.
    assert excluded and excluded[0].warn == STALE_ROLE_WARN
    assert live == []


def test_calibrated_probability_uses_prior_and_caps() -> None:
    assert calibrated_probability(1.0, 0.5, 9) < 1.0
    assert calibrated_probability(1.0, 0.5, 9) <= 0.92
    assert calibrated_probability(0.0, 0.5, 0) >= 0.02
    # More games move the model further from the market prior.
    few = calibrated_probability(0.9, 0.5, 4)
    many = calibrated_probability(0.9, 0.5, 40)
    assert few < many


def test_starter_volume_filter_drops_relief_appearances() -> None:
    plays: list[dict[str, object]] = []
    plays.append({"week": 3, "team": "CLE", "passer": "S.Sanders",
                  "pass_attempt": 1, "passing_yards": 0})
    for _ in range(2):
        plays.append({"week": 8, "team": "CLE", "passer": "S.Sanders",
                      "pass_attempt": 1, "passing_yards": 1})
    for _ in range(36):
        plays.append({"week": 9, "team": "CLE", "passer": "S.Sanders",
                      "pass_attempt": 1, "passing_yards": 297 / 36})
    plays.append({"week": 12, "team": "CLE", "passer": "S.Sanders",
                  "pass_attempt": 1, "passing_yards": 0})
    book = means_from_plays(plays, before_week=14)
    rates = [
        rate for rate in book.rates if rate.stat == "pass_yds" and "Sanders" in rate.name
    ]
    assert len(rates) == 1
    assert rates[0].games == 1
    assert rates[0].samples == (297.0,)


def test_stale_role_quarantine_catches_the_week14_bugs() -> None:
    cases = [
        # (name, team, opp, stat, line, side, median, games, family)
        ("Deion Burks", "IND", "PHI", "rec_yds", 10.5, "less", 2.0, 9, "poisson"),
        ("Tony Pollard", "TEN", "DET", "rec_yds", 17.5, "less", 2.0, 11, "poisson"),
        ("Jaylen Wright", "MIA", "CHI", "rush_yds", 29.5, "less", 7.0, 9, "lognormal"),
        ("Shedeur Sanders", "CLE", "ATL", "pass_yds", 181.5, "less", 1.0, 4, "poisson"),
        # A demoted player: the market line collapsed far below the median.
        ("Alvin Kamara", "NO", "CAR", "rush_yds", 3.5, "more", 15.0, 9, "lognormal"),
    ]
    lines = [
        _line(name, team, opp, stat=stat, line=line, side=side)
        for name, team, opp, stat, line, side, _median, _games, _family in cases
    ]
    def key(name: str) -> str:
        return name.lower().replace(" ", "_")

    dists = {
        (key(name), stat): _dist(stat, median, 0.0, games, family)
        for name, _team, _opp, stat, _line, _side, median, games, family in cases
    }
    live, excluded = evaluate_legs(lines, dists, implied_p=0.5)
    assert live == []
    assert {leg.warn for leg in excluded} == {STALE_ROLE_WARN}
    assert {leg.line.player_name for leg in excluded} == {case[0] for case in cases}


def test_a_normal_line_is_not_quarantined() -> None:
    lines = [_line("Kyren Williams", "LAR", "SF", stat="rush_yds", line=41.5)]
    dists = {("kyren_williams", "rush_yds"): _dist("rush_yds", 40.0, 20.0, 12, "lognormal")}
    live, excluded = evaluate_legs(lines, dists, implied_p=0.5)
    assert excluded == []
    assert len(live) == 1


def _lotto_ticket() -> CardTicket:
    leg = CardLeg(
        player_name="Bijan Robinson",
        player_key="bijan_robinson",
        team="ATL",
        opp="CLE",
        market="anytime_td",
        side="more",
        line=None,
        odds=-155,
        model_p=0.307096,
        market_p=0.607843,
        edge=-0.300747,
        game_id="ATL@CLE",
        kick_et="1:00 PM ET",
    )
    return CardTicket("lotto-1", "lotto", (leg,), 1.5)


def test_lotto_rows_serialize_with_tier(tmp_path: Path) -> None:
    ticket = _lotto_ticket()
    rows = ledger_rows([ticket])
    assert rows[0]["tier"] == "lotto"
    assert rows[0]["leg_status"] == "PENDING"
    assert rows[0]["paper"] == "false"
    assert rows[0]["actual"] == ""
    assert rows[0]["line"] == ""
    recs = prelock_legs([ticket])
    assert recs[0]["tier"] == "lotto"
    assert recs[0]["ticket_id"] == "lotto-1"
    assert recs[0]["paper"] is False

    path = tmp_path / "ledger.csv"
    write_csv(path, rows, LEDGER_FIELDS)
    with path.open(newline="", encoding="utf-8") as handle:
        written = list(csv.DictReader(handle))
    assert written[0]["tier"] == "lotto"
