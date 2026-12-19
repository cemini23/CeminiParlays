from __future__ import annotations

from datetime import date
from pathlib import Path

from ceminiparlays.environment import unknown_roof_warnings
from ceminiparlays.prelock import NO_EVIDENCE
from ceminiparlays.slate_inputs import (
    InjuryNote,
    MeanBook,
    Rate,
    RosterPerson,
    Scratch,
    SlateGame,
    Starter,
    _scratches,
    _starter_for_team,
    break_even_american,
    build_desk,
    desk_is_present,
    distribution_rows,
    kickoff_period,
    name_parts,
    nfl_week,
    parse_details_spreads,
    render_step_a,
    roof_plan,
    roster_people,
    screen_legs,
    write_desk,
)

SLATE = date(2026, 12, 13)
RETRIEVED = "2026-12-13 09:40 AM ET"


def _event(
    *,
    event_id: str,
    away: str,
    home: str,
    away_id: str,
    home_id: str,
    when: str,
    details: str = "",
    total: float | None = None,
    spread_field: float | None = None,
    indoor: bool = False,
) -> dict:
    odds: dict = {}
    if details or total is not None or spread_field is not None:
        odds = {
            "provider": {"name": "DraftKings"},
            "details": details,
            "overUnder": total,
            "spread": spread_field,
        }
    return {
        "id": event_id,
        "competitions": [
            {
                "date": when,
                "venue": {"fullName": "Stadium", "indoor": indoor},
                "competitors": [
                    {"homeAway": "away", "team": {"id": away_id, "abbreviation": away}},
                    {"homeAway": "home", "team": {"id": home_id, "abbreviation": home}},
                ],
                "odds": [odds] if odds else [],
            }
        ],
    }


def _scoreboard() -> dict:
    return {
        "events": [
            _event(
                event_id="1",
                away="KC",
                home="CIN",
                away_id="12",
                home_id="4",
                when="2026-12-13T18:00:00Z",
                details="KC -2.5",
                total=49.5,
                spread_field=2.5,
            ),
            _event(
                event_id="2",
                away="TEN",
                home="DET",
                away_id="10",
                home_id="8",
                when="2026-12-13T18:00:00Z",
                details="DET -9.5",
                total=53.5,
                indoor=True,
            ),
            _event(
                event_id="3",
                away="LAC",
                home="LV",
                away_id="24",
                home_id="13",
                when="2026-12-13T21:05:00Z",
                details="LV -3",
                total=43.5,
                indoor=True,
            ),
            _event(
                event_id="4",
                away="ATL",
                home="CLE",
                away_id="1",
                home_id="5",
                when="2026-12-13T18:00:00Z",
            ),
            _event(
                event_id="5",
                away="HOU",
                home="WSH",
                away_id="34",
                home_id="28",
                when="2026-12-13T18:00:00Z",
                details="HOU -3",
                total=45.5,
            ),
            _event(
                event_id="6",
                away="BUF",
                home="GB",
                away_id="2",
                home_id="9",
                when="2026-12-14T01:20:00Z",
                details="BUF -2.5",
                total=51.5,
            ),
        ]
    }


def _depth(first: str, second: str) -> dict:
    return {
        "depthchart": [
            {
                "positions": {
                    "qb": {"athletes": [{"displayName": first}, {"displayName": second}]}
                }
            }
        ]
    }


def _hourly() -> dict:
    return {
        "properties": {
            "periods": [
                {
                    "startTime": "2026-12-13T13:00:00-05:00",
                    "endTime": "2026-12-13T14:00:00-05:00",
                    "temperature": 41,
                    "windSpeed": "12 mph",
                    "windDirection": "NW",
                    "windGust": "18 mph",
                    "probabilityOfPrecipitation": {"value": 20},
                    "shortForecast": "Cloudy",
                }
            ]
        }
    }


def _desk():
    depth = {
        "12": _depth("Patrick Mahomes", "Chris Oladokun"),
        "4": _depth("Joe Burrow", "Jake Browning"),
        "10": _depth("Cam Ward", "Brandon Allen"),
        "8": _depth("Jared Goff", "Nate Sudfeld"),
        "24": _depth("Justin Herbert", "Taylor Heinicke"),
        "13": _depth("Geno Smith", "Aidan O'Connell"),
        "1": _depth("Michael Penix Jr.", "Kirk Cousins"),
        "5": _depth("Shedeur Sanders", "Deshaun Watson"),
        "34": _depth("Davis Mills", "C.J. Stroud"),
        "28": _depth("Jayden Daniels", "Marcus Mariota"),
    }
    roster = {
        "34": {
            "athletes": [
                {
                    "position": "offense",
                    "items": [
                        {
                            "displayName": "C.J. Stroud",
                            "position": {"abbreviation": "QB"},
                            "status": {"type": "active"},
                        },
                        {
                            "displayName": "Evan Beerntsen",
                            "position": {"abbreviation": "TE"},
                            "status": {"type": "practice-squad"},
                        },
                    ],
                }
            ]
        }
    }
    injuries = {
        "injuries": [
            {
                "id": "4",
                "displayName": "Cincinnati Bengals",
                "injuries": [
                    {
                        "status": "Out",
                        "athlete": {
                            "displayName": "Tee Higgins",
                            "position": {"abbreviation": "WR"},
                        },
                    },
                    {
                        "status": "Questionable",
                        "athlete": {
                            "displayName": "Ja'Marr Chase",
                            "position": {"abbreviation": "WR"},
                        },
                    },
                    {
                        "status": "Doubtful",
                        "athlete": {
                            "displayName": "Samaje Perine",
                            "position": {"abbreviation": "RB"},
                        },
                    },
                    {
                        "status": "Injured Reserve",
                        "athlete": {
                            "displayName": "Joe Burrow",
                            "position": {"abbreviation": "QB"},
                        },
                    },
                ],
            }
        ]
    }
    hourly = {home: _hourly() for home in ("CIN", "CLE", "WAS")}
    sources = {home: "https://api.weather.gov/gridpoints/TEST/1,1/forecast/hourly" for home in hourly}
    return build_desk(
        slate=SLATE,
        scoreboard=_scoreboard(),
        depth_by_team_id=depth,
        roster_by_team_id=roster,
        injuries=injuries,
        hourly_by_home=hourly,
        nws_source_by_home=sources,
        retrieved=RETRIEVED,
    )


def test_week_and_spread_math() -> None:
    assert nfl_week(date(2026, 12, 13)) == 14
    assert nfl_week(date(2026, 12, 6)) == 13
    assert nfl_week(date(2026, 11, 22)) == 11
    assert nfl_week(date(2026, 12, 10)) == 14
    assert parse_details_spreads("JAC -3", "JAX", "IND") == (-3.0, 3.0)
    assert parse_details_spreads("PK", "KC", "CIN") == (0.0, 0.0)
    assert parse_details_spreads("", "KC", "CIN") is None


def test_break_even_needs_a_real_probability() -> None:
    assert break_even_american(0.6) == "-150"
    assert break_even_american(0.4) == "+150"
    assert break_even_american(None) == NO_EVIDENCE
    assert break_even_american(0.0) == NO_EVIDENCE
    assert break_even_american(1.0) == NO_EVIDENCE


def test_fixed_domes_do_not_call_nws_and_retractable_stays_unknown() -> None:
    det = roof_plan("DET")
    lv = roof_plan("LV")
    atl = roof_plan("ATL")
    assert det.roof_state == "fixed_dome" and det.fetch_nws is False
    assert lv.roof_state == "fixed_dome" and lv.fetch_nws is False
    assert atl.roof_state == "unknown" and atl.fetch_nws is True
    assert roof_plan("ZZZ").fetch_nws is False


def test_daytime_desk_drops_the_night_game_and_confirms_stroud(tmp_path: Path) -> None:
    desk = _desk()
    assert [game.game_id for game in desk.games if game.home == "GB"] == []
    assert any(label.startswith("BUF@GB") for label in desk.excluded)
    kc = desk.environment[("KC", "CIN")]
    cin = desk.environment[("CIN", "KC")]
    assert kc.spread == -2.5
    assert kc.implied_total == 26.0
    assert cin.spread == 2.5
    assert cin.implied_total == 23.5
    assert desk.environment[("DET", "TEN")].roof_state == "fixed_dome"
    assert desk.environment[("LV", "LAC")].roof_state == "fixed_dome"
    assert desk.environment[("DET", "TEN")].wind_mph is None
    assert desk.environment[("CIN", "KC")].wind_mph == 12
    assert desk.environment[("CIN", "KC")].precip_pop == 20
    assert desk.environment[("ATL", "CLE")].spread is None
    assert desk.environment[("ATL", "CLE")].implied_total is None
    assert desk.roof_warnings == ()
    hou = next(row for row in desk.starters if row.team == "HOU")
    assert hou.starter == "C.J. Stroud"
    assert hou.status == "CONFIRMED"
    cin_qb = next(row for row in desk.starters if row.team == "CIN")
    assert cin_qb.starter == "Jake Browning"
    assert cin_qb.status == "CONFIRMED"
    assert "Joe Burrow" in cin_qb.backups_hard_exclude
    assert any(row.player == "Ja'Marr Chase" for row in desk.questionable)
    names = {row.player for row in desk.scratches}
    assert "Tee Higgins" in names
    assert "Samaje Perine" in names
    assert "Joe Burrow" in names
    assert "Evan Beerntsen" in names
    assert "Ja'Marr Chase" not in names
    tokens = {row.player: row.token for row in desk.scratches}
    assert tokens["Joe Burrow"] == "ir"
    assert tokens["Samaje Perine"] == "doubtful"
    assert tokens["Evan Beerntsen"] == "practice-squad"
    write_desk(tmp_path, desk, source_url="https://example.test/scoreboard", retrieved=RETRIEVED)
    assert desk_is_present(tmp_path, SLATE)
    assert unknown_roof_warnings(desk.environment) == []
    text = render_step_a(
        tmp_path,
        SLATE,
        excludes=["Jahmyr Gibbs", "D'Andre Swift"],
        exclude_note="pre-11:30 AM ET screen. Re-confirm at 11:30 AM ET. Not a season scratch.",
        live_strict=False,
        max_tickets_per_leg=1,
        budget="10-20",
        pbp=None,
    )
    assert "STOP" in text
    assert "prelock_2026-12-13.json was not written" in text
    assert "live_strict=off" in text
    assert "max_tickets_per_leg=1" in text
    assert "C.J. Stroud HOU@WAS" in text
    assert "model_prob" in text
    assert not (tmp_path / "prelock_2026-12-13.json").exists()


def test_nws_hour_must_contain_the_kickoff() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    kickoff = datetime(2026, 12, 13, 13, 0, tzinfo=ZoneInfo("America/New_York"))
    assert kickoff_period(_hourly(), kickoff) is not None
    later = datetime(2026, 12, 13, 16, 25, tzinfo=ZoneInfo("America/New_York"))
    assert kickoff_period(_hourly(), later) is None


def test_screen_excludes_scratches_and_keeps_the_q4_floor() -> None:
    assert name_parts("C.J. Stroud") == name_parts("C.Stroud")
    starters = [
        Starter(
            slate_date="2026-12-13",
            week=14,
            team="DET",
            opp="TEN",
            kickoff_et="1:00 PM ET",
            event_id="2",
            starter="Jared Goff",
            starter_injury_status="not listed",
            status="CONFIRMED",
            backups_hard_exclude="",
            flagged_inactive_or_q_exclude="",
            sources="",
            injuries_source="",
        )
    ]
    scratches = [
        Scratch("Samaje Perine", "CIN", "RB", "doubtful", "", "", "CLAIMED"),
    ]
    roster = [
        RosterPerson("Jahmyr Gibbs", "DET", "RB", "active", "", ""),
        RosterPerson("David Montgomery", "DET", "RB", "active", "", ""),
        RosterPerson("Samaje Perine", "CIN", "RB", "active", "", ""),
        RosterPerson("Jared Goff", "DET", "QB", "active", "", ""),
    ]
    gibbs_rush = Rate("DET", "J.Gibbs", "rush_yds", 85.0, 4)
    mont_rush = Rate("DET", "D.Montgomery", "rush_yds", 40.0, 4)
    perine_rush = Rate("CIN", "S.Perine", "rush_yds", 30.0, 4)
    gibbs_q4 = Rate("DET", "J.Gibbs", "receptions_q4", 1.25, 4)
    mont_q4 = Rate("DET", "D.Montgomery", "receptions_q4", 1.0, 4)
    low_touch = Rate("DET", "Z.White", "receptions_q4", 0.5, 4)
    book = MeanBook(
        source="fixture",
        rates=(gibbs_rush, mont_rush, perine_rush, gibbs_q4, mont_q4, low_touch),
        last_touches={
            ("DET", "j", "gibbs"): 8.0,
            ("DET", "d", "montgomery"): 6.0,
            ("CIN", "s", "perine"): 5.0,
            ("DET", "z", "white"): 1.0,
        },
    )
    roster.append(RosterPerson("Zamir White", "DET", "RB", "active", "", ""))
    sections, notes = screen_legs(
        starters=starters,
        scratches=scratches,
        roster=roster,
        means=book,
        excludes=["Jahmyr Gibbs", "D'Andre Swift"],
    )
    rush_names = [leg.player_game for leg in sections["rush_yds"]]
    assert sections["receptions_q4"] == []
    assert sections["rec_yds_q4"] == []
    assert "q4_rb_markets=banned" in notes
    assert all("Gibbs" not in name for name in rush_names)
    assert all("Perine" not in name for name in rush_names)
    assert any("Montgomery" in name for name in rush_names)
    assert sections["pass_yds"][0].model_prob == NO_EVIDENCE
    assert sections["pass_yds"][0].break_even_odds == NO_EVIDENCE
    assert sections["pass_yds"][0].side == NO_EVIDENCE


def _game() -> SlateGame:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return SlateGame(
        event_id="9",
        game_id="2026-12-13-NO@CAR",
        away="NO",
        home="CAR",
        away_id="18",
        home_id="29",
        kickoff=datetime(2026, 12, 13, 13, 0, tzinfo=ZoneInfo("America/New_York")),
        venue="",
        provider="",
        details="",
        over_under=None,
        away_spread=None,
        home_spread=None,
    )


def test_out_qb1_advances_to_the_next_healthy_qb() -> None:
    starter = _starter_for_team(
        game=_game(),
        team="NO",
        opp="CAR",
        team_id="18",
        chart=["Tyler Shough", "Spencer Rattler", "Zach Wilson"],
        notes=[InjuryNote("Tyler Shough", "NO", "QB", "Out", "out")],
        roster=[
            RosterPerson("Tyler Shough", "NO", "QB", "active", "", ""),
            RosterPerson("Spencer Rattler", "NO", "QB", "active", "", ""),
        ],
        week=14,
        slate=SLATE,
        retrieved=RETRIEVED,
    )
    assert starter.starter == "Spencer Rattler"
    assert starter.status == "CONFIRMED"
    assert "Tyler Shough (Out)" in starter.backups_hard_exclude


def test_hard_out_operator_qb_walks_the_depth_chart() -> None:
    starter = _starter_for_team(
        game=_game(),
        team="HOU",
        opp="WAS",
        team_id="34",
        chart=["Davis Mills", "C.J. Stroud"],
        notes=[InjuryNote("C.J. Stroud", "HOU", "QB", "Out", "out")],
        roster=[RosterPerson("Davis Mills", "HOU", "QB", "active", "", "")],
        week=14,
        slate=SLATE,
        retrieved=RETRIEVED,
    )
    assert starter.starter == "Davis Mills"
    assert starter.status == "CONFIRMED"
    assert "C.J. Stroud (Out)" in starter.backups_hard_exclude


def test_roster_injured_reserve_is_scratched_when_the_feed_omits_him() -> None:
    people = roster_people(
        {
            "athletes": [
                {
                    "displayName": "Puka Nacua",
                    "position": {"abbreviation": "WR"},
                    "status": {"type": "day-to-day", "name": "Day-To-Day"},
                    "injuries": [{"status": "Injured Reserve", "type": None, "details": {}}],
                },
                {
                    "displayName": "Cooper Kupp",
                    "position": {"abbreviation": "WR"},
                    "status": {"type": "day-to-day"},
                    "injuries": [{"status": "Questionable"}],
                },
                {
                    "displayName": "Practice Ir",
                    "position": {"abbreviation": "WR"},
                    "status": {"type": "practice-squad"},
                    "injuries": [{"status": "Injured Reserve"}],
                },
            ]
        },
        "LAR",
        "roster-source",
        RETRIEVED,
    )
    scratches = _scratches([], people, injury_source="league-feed", retrieved=RETRIEVED)
    tokens = {row.player: row.token for row in scratches}
    sources = {row.player: row.source for row in scratches}
    assert tokens["Puka Nacua"] == "ir"
    assert sources["Puka Nacua"] == "roster-source"
    assert "Cooper Kupp" not in tokens
    assert tokens["Practice Ir"] == "ir"
    fed = _scratches(
        [InjuryNote("Puka Nacua", "LAR", "WR", "Injured Reserve", "ir")],
        people,
        injury_source="league-feed",
        retrieved=RETRIEVED,
    )
    puka = next(row for row in fed if row.player == "Puka Nacua")
    assert puka.source == "league-feed"
    assert puka.token == "ir"


def test_distribution_rows_skip_ir_and_low_touch_q4() -> None:
    book = MeanBook(
        source="fixture",
        rates=(
            Rate("DET", "J.Gibbs", "rush_yds", 85.0, 4, samples=(70.0, 80.0, 90.0, 100.0)),
            Rate("DET", "Z.White", "receptions_q4", 1.0, 4, samples=(1.0, 1.0, 1.0, 1.0)),
            Rate("LAR", "P.Nacua", "rec_yds", 100.0, 4, samples=(90.0, 100.0, 110.0, 120.0)),
        ),
        last_touches={
            ("DET", "j", "gibbs"): 4.0,
            ("DET", "z", "white"): 1.0,
            ("LAR", "p", "nacua"): 6.0,
        },
    )
    roster = [
        RosterPerson("Jahmyr Gibbs", "DET", "RB", "active", "", ""),
        RosterPerson("Zamir White", "DET", "RB", "active", "", ""),
        RosterPerson(
            "Puka Nacua",
            "LAR",
            "WR",
            "day-to-day",
            "",
            "",
            injury_status="Injured Reserve",
        ),
    ]
    rows = distribution_rows(book, roster)
    assert [row["player_key"] for row in rows] == ["jahmyr_gibbs"]
    assert rows[0]["stat_type"] == "rush_yds"
    assert rows[0]["family"] == "lognormal"
    assert rows[0]["median"] == "85.000000"
