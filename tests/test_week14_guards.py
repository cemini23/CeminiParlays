"""Week 14 guards: quarter ban, env fail-closed, short cards, exposure, grade."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from ceminiparlays.cli import build_parser, main
from ceminiparlays.compose import (
    compose_tickets,
    exposure_report,
    leg_exposure_breaches,
    write_dated_card_files,
)
from ceminiparlays.grade import (
    assert_ledger_schema,
    grade_ledger,
)
from ceminiparlays.io import LineRow
from ceminiparlays.markets import is_banned_quarter_prop, parse_markets
from ceminiparlays.roster import (
    apply_active_teams,
    load_roster,
    reconcile_roster,
    roster_mismatch,
)
from ceminiparlays.slips import evaluate_legs
from ceminiparlays.week14_card import (
    CardLeg,
    CardTicket,
    build_combo_lotto,
    format_card,
)

ROOT = Path(__file__).resolve().parents[1]
LINES = (
    "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
    "line_type,captured_at,injury_status,book_over,book_under,leg_odds,fair_p\n"
    "s,hardrock,Josh Allen,josh_allen,BUF,MIA,pass_yds,249.5,more,"
    "standard,,,-110,-110,-110,0.58\n"
    "s,hardrock,Saquon Barkley,saquon_barkley,PHI,ATL,rush_yds,89.5,more,"
    "standard,,,-110,-110,-110,0.57\n"
)


def _quarter_line() -> LineRow:
    return LineRow(
        slate_id="s",
        platform="hardrock",
        player_name="Late Catch",
        player_key="late_catch",
        team="MIA",
        opponent="LV",
        stat_type="receptions_q4",
        line=0.5,
        side="more",
        line_type="quarter",
        captured_at="",
        displayed_multiplier=None,
        injury_status="",
        book_over=-110,
        book_under=-110,
        leg_odds=-110,
        fair_p=0.6,
    )


def _prop(name: str, team: str) -> LineRow:
    return LineRow(
        slate_id="s",
        platform="hardrock",
        player_name=name,
        player_key="",
        team=team,
        opponent="HOU",
        stat_type="rec_yds",
        line=62.5,
        side="more",
        line_type="standard",
        captured_at="",
        displayed_multiplier=None,
        injury_status="",
        book_over=-110,
        book_under=-110,
    )


def test_quarter_props_are_rejected_before_scoring_and_composition() -> None:
    for token in (
        "pass_yds_q4",
        "receptions_q1",
        "receptions_q4",
        "1Q receptions",
        "4q rushing yards",
        "quarter touchdowns",
        "total_q3",
    ):
        assert is_banned_quarter_prop(token) is True
        with pytest.raises(ValueError, match="BANNED_QUARTER_PROP"):
            parse_markets(token)
    assert is_banned_quarter_prop("interceptions") is False
    assert is_banned_quarter_prop("receptions") is False
    live, excluded = evaluate_legs([_quarter_line()], {}, 0.5, platform="hardrock")
    assert live == []
    assert excluded[0].warn == "banned-quarter"
    assert excluded[0].model_p is None
    tickets = compose_tickets(
        excluded,
        n_tickets=1,
        sizes=[1],
        min_odds=None,
        max_odds=None,
        markets=None,
        environment=None,
        allow_bench_blowout=True,
    )
    assert tickets == []


def test_environment_blanks_fail_closed_for_every_env_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = tmp_path / "lines.csv"
    lines.write_text(LINES, encoding="utf-8")
    env_path = tmp_path / "environment.csv"
    env_path.write_text(
        "game_id,team,opp,implied_total,spread,roof\n"
        "MIA@BUF,BUF,MIA,,,open\n"
        "MIA@BUF,MIA,BUF,21.0,2.5,open\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"
    code = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--environment",
            str(env_path),
            "--no-require-env-odds",
            "--legs",
            "2",
            "--n-tickets",
            "1",
            "--no-roster",
            "--no-strict",
            "--out-dir",
            str(out_dir),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "ENV_ODDS_INCOMPLETE" in captured.err
    assert "null implied_total" in captured.err
    assert not (out_dir / "compose_itt.json").exists()
    assert not (out_dir / "card.txt").exists()
    assert not (out_dir / "environment.csv").exists()


def test_short_card_exits_2_unless_the_opt_in_flag_is_set(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = tmp_path / "lines.csv"
    lines.write_text(LINES, encoding="utf-8")
    dists = tmp_path / "distributions.csv"
    dists.write_text(
        "player_name,player_key,stat_type,median,sigma,family,games\n"
        "Josh Allen,josh_allen,pass_yds,260,40,lognormal,8\n"
        "Saquon Barkley,saquon_barkley,rush_yds,95,20,lognormal,8\n",
        encoding="utf-8",
    )
    short = tmp_path / "short"
    code = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--legs",
            "2",
            "--n-tickets",
            "5",
            "--no-roster",
            "--no-strict",
            "--slate-date",
            "2026-12-13",
            "--out-dir",
            str(short),
        ]
    )
    assert code == 2
    assert "COMPOSED_SHORTFALL" in capsys.readouterr().out
    allowed = tmp_path / "allowed"
    allowed_code = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--legs",
            "2",
            "--n-tickets",
            "5",
            "--allow-short-card",
            "--no-roster",
            "--no-strict",
            "--slate-date",
            "2026-12-13",
            "--out-dir",
            str(allowed),
        ]
    )
    captured = capsys.readouterr()
    assert allowed_code == 0
    assert "COMPOSED_SHORTFALL" in captured.out
    card = (allowed / "hardrock_card_2026-12-13.csv").read_text(encoding="utf-8")
    assert "displayed_odds" in card
    assert "model_prob" in card
    assert "tier" in card
    assert "paper" in card
    prelock = (allowed / "prelock_2026-12-13.json").read_text(encoding="utf-8")
    assert "displayed_odds" in prelock
    assert "model_prob" in prelock
    for command, out_name in (("rank", "edges.csv"), ("run", "edges.csv")):
        folder = tmp_path / command
        folder.mkdir()
        argv = [
            command,
            "--lines",
            str(lines),
            "--distributions",
            str(dists),
            "--n-tickets",
            "5",
            "--no-roster",
            "--no-strict",
            "--n-sims",
            "20",
        ]
        if command == "rank":
            argv.extend(["--out", str(folder / out_name)])
        else:
            argv.extend(["--out-dir", str(folder)])
        denied = main(argv)
        assert denied == 2
        capsys.readouterr()
        opted = main([*argv, "--allow-short-card"])
        assert opted == 0
        capsys.readouterr()
    parser = build_parser()
    for command in ("rank", "run", "compose"):
        extra = ["--distributions", "dist.csv"] if command != "compose" else []
        args = parser.parse_args(
            [command, "--lines", "lines.csv", *extra, "--allow-short-card"]
        )
        assert args.allow_short_card is True


def test_official_roster_keeps_2026_team_moves() -> None:
    roster = load_roster()
    assert roster_mismatch(_prop("Darnell Mooney", "NYG"), roster) is None
    assert roster_mismatch(_prop("Mike Evans", "SF"), roster) is None
    assert roster_mismatch(_prop("Kenneth Walker III", "KC"), roster) is None
    stale = apply_active_teams(roster, {"Darnell Mooney": "ATL"})
    assert roster_mismatch(_prop("Darnell Mooney", "NYG"), stale) == "wrong-team"
    updated, warnings = reconcile_roster(stale, {"Darnell Mooney": "NYG"})
    assert any(
        "TEAM_MISMATCH" in note and "static=ATL" in note and "official=NYG" in note
        for note in warnings
    )
    assert roster_mismatch(_prop("Darnell Mooney", "NYG"), updated) is None
    assert roster_mismatch(_prop("DJ Moore", "CHI"), roster) == "wrong-team"


def test_exposure_summary_flags_a_repeated_leg() -> None:
    bell = SimpleNamespace(
        line=SimpleNamespace(
            player_key="chris_bell",
            player_name="Chris Bell",
            stat_type="receptions",
            side="less",
            line=1.5,
        )
    )
    other = SimpleNamespace(
        line=SimpleNamespace(
            player_key="kyren_williams",
            player_name="Kyren Williams",
            stat_type="rush_yds",
            side="more",
            line=22.5,
        )
    )
    report = exposure_report([[bell, other], [bell]], {1: 3.50, 2: 5.00})
    assert report[0] == "EXPOSURE unique_legs=2 ticket_leg_rows=3"
    assert any("chris_bell receptions less 1.5" in line and "stake=8.50" in line for line in report)
    assert leg_exposure_breaches([[bell], [bell]], {1: 3.5, 2: 5.0}, 8.0)
    assert leg_exposure_breaches([[bell], [bell]], {1: 3.5, 2: 5.0}, 9.0) == []
    view = CardLeg(
        "Chris Bell",
        "chris_bell",
        "MIA",
        "CHI",
        "receptions",
        "less",
        1.5,
        140,
        0.48,
        0.42,
        0.06,
    )
    text = format_card(
        {
            "core": [CardTicket("HR14-1", "core", (view,), 3.5)],
            "lotto": [CardTicket("HR14-6", "lotto", (view,), 5.0)],
        }
    )
    assert "EXPOSURE unique_legs=1 ticket_leg_rows=2" in text
    assert "stake=8.50" in text
    kept = SimpleNamespace(
        line=SimpleNamespace(
            player_key="ashton_jeanty",
            player_name="Ashton Jeanty",
            team="LV",
            opponent="LAC",
            stat_type="rec_yds",
            side="more",
            line=25.5,
            injury_status="",
            leg_odds=-120,
            book_over=-120,
            book_under=-110,
        ),
        model_p=0.61,
        prop_edge=0.08,
        market_implied_p=0.53,
    )
    blocked = SimpleNamespace(
        line=SimpleNamespace(
            player_key="chris_bell",
            player_name="Chris Bell",
            team="MIA",
            opponent="CHI",
            stat_type="receptions",
            side="less",
            line=1.5,
            injury_status="",
            leg_odds=140,
            book_over=-160,
            book_under=140,
        ),
        model_p=0.48,
        prop_edge=0.06,
        market_implied_p=0.42,
    )
    combo = build_combo_lotto(
        [blocked, kept],
        {},
        blocked={("chris_bell", "receptions", "less", 1.5)},
    )
    assert [leg.player_key for leg in combo] == ["ashton_jeanty"]


def test_grade_anytime_td_boost_columns_and_both_hit_rates(tmp_path: Path) -> None:
    assert_ledger_schema(
        ["boost_pct", "displayed_boosted_payout", "note_column"]
    )
    path = tmp_path / "ledger.csv"
    path.write_text(
        "ticket_id,platform,mode,multiplier,player_name,market,direction,line,"
        "actual,total_tds,ticket_stake_usd,boost_pct,displayed_boosted_payout,note\n"
        "W,hardrock,standard,3,Kenneth Walker III,anytime_td,over,,,"
        "1,10,25,30,ok\n"
        "L,hardrock,standard,2,Darnell Mooney,receptions,over,4.5,1,,10,,,\n"
        "R1,hardrock,standard,2,Chris Bell,receptions,less,1.5,0,,3.50,,,\n"
        "R2,hardrock,standard,2,Chris Bell,receptions,less,1.5,0,,5.00,,,\n",
        encoding="utf-8",
    )
    summary = grade_ledger(path)
    assert summary.n_slips == 4
    assert summary.hits == 3
    assert summary.pnl == pytest.approx(18.5)
    assert any(note.startswith("BOOST_CAPPED W ") for note in summary.boost_notes)
    assert summary.ticket_leg_hits == 3
    assert summary.ticket_leg_misses == 1
    assert summary.ticket_leg_hit_rate == pytest.approx(0.75)
    assert summary.unique_leg_hits == 2
    assert summary.unique_leg_misses == 1
    assert summary.unique_leg_hit_rate == pytest.approx(2 / 3)
    week = grade_ledger(ROOT / "config" / "week14" / "ledger_2026-12-13.csv")
    assert week.hold_tickets == [
        "core-001",
        "core-002",
        "core-003",
        "core-004",
        "lotto-1",
        "lotto-2",
    ]
    assert week.n_slips == 0
    assert week.stake == 0
    assert week.pnl == 0
    assert week.ticket_leg_hit_rate == 0
    assert week.unique_leg_hit_rate == 0


def test_dated_card_keeps_the_prelock_columns(tmp_path: Path) -> None:
    from ceminiparlays.slips import EvaluatedLeg

    line = LineRow(
        slate_id="s",
        platform="hardrock",
        player_name="Josh Allen",
        player_key="josh_allen",
        team="BUF",
        opponent="MIA",
        stat_type="pass_yds",
        line=249.5,
        side="more",
        line_type="standard",
        captured_at="",
        displayed_multiplier=None,
        injury_status="",
        book_over=-110,
        book_under=-110,
        leg_odds=-110,
        fair_p=0.58,
    )
    leg = EvaluatedLeg(
        line=line,
        fair_p=0.58,
        implied_p=0.52,
        edge=0.06,
        source="fair",
        family="lognormal",
        median=260.0,
        warn="",
        model_p=0.58,
    )
    write_dated_card_files(tmp_path, "2026-12-13", [[leg]], "# card\n", "hardrock")
    text = (tmp_path / "hardrock_card_2026-12-13.csv").read_text(encoding="utf-8")
    assert "displayed_odds" in text.splitlines()[0]
    assert "model_prob" in text.splitlines()[0]
    assert "tier" in text.splitlines()[0]
    assert "paper" in text.splitlines()[0]
    assert "josh_allen" in text
