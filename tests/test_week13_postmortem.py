"""Week 13 postmortem: paper grades, pre-lock prices, roofs, and card caps."""

import csv
import json
from pathlib import Path

import pytest

from ceminiparlays.cli import main
from ceminiparlays.compose import (
    FilterDrops,
    cap_live_slip_sizes,
    compose_tickets,
    filter_live_card_legs,
    live_odds_gaps,
    shared_leg_warnings,
    write_dated_card_files,
)
from ceminiparlays.environment import (
    apply_roof_overrides,
    discover_environment_odds,
    env_for,
    fill_environment_from_odds_csv,
    merge_environment_odds,
    read_environment,
    read_roof_overrides,
    resolve_roof_state,
    unknown_roof_warnings,
)
from ceminiparlays.grade import NO_EVIDENCE, grade_ledger, write_grade
from ceminiparlays.io import LineRow
from ceminiparlays.odds import american_to_implied
from ceminiparlays.prelock import (
    PRELOCK_FIELDS,
    prelock_record,
    save_prelock_snapshot,
)
from ceminiparlays.q4_checkdown import filter_q4_rb_candidates, q4_rb_role_eligible
from ceminiparlays.season_ledger import read_ledger
from ceminiparlays.slips import EvaluatedLeg

RETRACTABLE = ("ATL", "ARI", "DAL", "HOU", "IND")
FIXED_DOMES = ("LV", "DET", "NO", "MIN")
LEDGER_FIELDS = (
    "platform",
    "mode",
    "legs",
    "sides",
    "lines",
    "actuals",
    "stake",
    "multiplier",
    "paper",
    "model_prob",
    "displayed_odds",
    "ticket_id",
    "side",
    "line",
    "actual",
)


def _write_ledger(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=LEDGER_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in LEDGER_FIELDS})


def _cash_row() -> dict[str, str]:
    return {
        "platform": "underdog",
        "mode": "standard",
        "legs": "2",
        "sides": "more|more",
        "lines": "265.5|62.5",
        "actuals": "280|71",
        "stake": "10",
        "multiplier": "3.5",
    }


def _paper(
    ticket_id: str,
    *,
    actual: str,
    line: str = "64.5",
    stake: str = "$0",
    model_prob: str = "",
    displayed_odds: str = "",
    use_singular: bool = False,
) -> dict[str, str]:
    row = {
        "platform": "hardrock",
        "mode": "standard",
        "legs": "1",
        "stake": stake,
        "paper": "true",
        "model_prob": model_prob,
        "displayed_odds": displayed_odds,
        "ticket_id": ticket_id,
    }
    if use_singular:
        row["side"] = "more"
        row["line"] = line
        row["actual"] = actual
    else:
        row["sides"] = "more"
        row["lines"] = line
        row["actuals"] = actual
    return row


def _leg(
    name: str,
    key: str,
    team: str,
    opp: str,
    stat: str,
    *,
    side: str = "more",
    edge: float = 0.2,
    line: float = 14.5,
    leg_odds: int | None = -110,
    fair_p: float = 0.6,
    model_p: float | None = None,
) -> EvaluatedLeg:
    row = LineRow(
        slate_id="s",
        platform="hardrock",
        player_name=name,
        player_key=key,
        team=team,
        opponent=opp,
        stat_type=stat,
        line=line,
        side=side,
        line_type="standard",
        captured_at="",
        displayed_multiplier=None,
        injury_status="",
        book_over=None if leg_odds is None or side != "more" else leg_odds,
        book_under=None if leg_odds is None or side != "less" else leg_odds,
        leg_odds=leg_odds,
    )
    return EvaluatedLeg(
        line=row,
        fair_p=fair_p,
        implied_p=0.5,
        edge=0.1,
        source="book",
        family="normal",
        median=line,
        warn="",
        model_p=model_p,
        prop_edge=edge,
    )


def _compose(legs: list[EvaluatedLeg], cap: int) -> list[list[EvaluatedLeg]]:
    return compose_tickets(
        legs,
        n_tickets=2,
        sizes=[2, 1],
        min_odds=None,
        max_odds=None,
        markets=None,
        environment=None,
        max_leg_reuse=2,
        max_tickets_per_leg=cap,
        drops=FilterDrops(),
    )


def test_paper_rows_grade_without_cash_or_a_price(tmp_path: Path) -> None:
    path = tmp_path / "ledger.csv"
    _write_ledger(
        path,
        [
            _cash_row(),
            _paper("PT-HIT", actual="80"),
            _paper("PT-MISS", actual="10"),
            _paper("PT-VOID", actual="64.5"),
            _paper("PT-BRIER", actual="40", line="20.5", stake="", model_prob="0.25"),
            _paper(
                "PT-PRICE",
                actual="30",
                line="12.5",
                stake="",
                model_prob="0.40",
                displayed_odds="+1122",
                use_singular=True,
            ),
        ],
    )
    cash_only = tmp_path / "cash.csv"
    _write_ledger(cash_only, [_cash_row()])
    cash = grade_ledger(cash_only)
    summary = grade_ledger(path)
    assert summary.n_slips == cash.n_slips == 1
    assert summary.hits == cash.hits == 1
    assert summary.stake == cash.stake == 10.0
    assert summary.pnl == cash.pnl
    assert summary.net_pnl == cash.net_pnl
    assert summary.cash_pnl == cash.cash_pnl
    assert summary.brier_pairs == []
    assert summary.hold_tickets == []
    assert "PT-HIT" not in summary.ticket_ids
    by_id = {str(item["ticket_id"]): item for item in summary.paper_grades}
    assert set(by_id) == {"PT-HIT", "PT-MISS", "PT-VOID", "PT-BRIER", "PT-PRICE"}
    for ticket_id in ("PT-HIT", "PT-MISS", "PT-VOID", "PT-BRIER"):
        assert by_id[ticket_id]["price"] == NO_EVIDENCE
        assert by_id[ticket_id]["payout"] == NO_EVIDENCE
        assert by_id[ticket_id]["stake"] == 0.0
    assert by_id["PT-HIT"]["result"] == "HIT"
    assert by_id["PT-MISS"]["result"] == "MISS"
    assert by_id["PT-VOID"]["result"] == "VOID"
    assert by_id["PT-BRIER"]["brier"] == pytest.approx((0.25 - 1.0) ** 2)
    assert by_id["PT-HIT"]["brier"] == NO_EVIDENCE
    assert by_id["PT-PRICE"]["result"] == "HIT"
    assert by_id["PT-PRICE"]["price"] == "+1122"
    assert by_id["PT-PRICE"]["payout"] == 0.0
    assert by_id["PT-PRICE"]["brier"] == pytest.approx((0.40 - 1.0) ** 2)
    out = tmp_path / "grade.json"
    write_grade(summary, out)
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["paper_grades"][0]["price"] == NO_EVIDENCE
    assert payload["stake"] == 10.0


def test_grade_cli_keeps_paper_off_the_season_cash_row(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.csv"
    _write_ledger(ledger, [_paper("PT-HIT", actual="80"), _paper("PT-MISS", actual="10")])
    out = tmp_path / "grade.json"
    season = tmp_path / "season.csv"
    code = main(
        [
            "grade",
            "--ledger",
            str(ledger),
            "--out",
            str(out),
            "--season-ledger",
            str(season),
            "--week",
            "13",
        ]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["n_slips"] == 0
    assert payload["stake"] == 0.0
    assert payload["pnl"] == 0.0
    assert payload["net_pnl"] == 0.0
    assert payload["brier_pairs"] == []
    assert [item["result"] for item in payload["paper_grades"]] == ["HIT", "MISS"]
    assert payload["paper_grades"][0]["price"] == NO_EVIDENCE
    assert payload["paper_grades"][0]["payout"] == NO_EVIDENCE
    assert payload["paper_grades"][0]["brier"] == NO_EVIDENCE
    row = read_ledger(season)[0]
    assert row["realized_roi_pct"] == ""
    assert row["n_brier_legs"] == "0"
    assert row["week"] == "13"


def test_prelock_snapshot_keeps_prices_and_warns_on_a_live_gap(tmp_path: Path) -> None:
    implied = round(american_to_implied(-110), 6)
    live = prelock_record(
        displayed_odds=-110,
        model_prob=0.55,
        market="pass_yds",
        side="more",
        line=249.5,
        paper=False,
        entity="josh_allen",
    )
    assert live["displayed_odds"] == -110
    assert live["implied_prob"] == implied
    assert live["model_prob"] == 0.55
    for field in PRELOCK_FIELDS:
        assert field in live
    blank = prelock_record(
        displayed_odds=None,
        model_prob=None,
        market="rush_yds",
        side="more",
        line=64.5,
        paper=False,
        entity="jahmyr_gibbs",
    )
    assert blank["displayed_odds"] == NO_EVIDENCE
    assert blank["model_prob"] == NO_EVIDENCE
    assert blank["implied_prob"] == NO_EVIDENCE
    paper_path = tmp_path / "paper.json"
    paper_notes = save_prelock_snapshot(paper_path, [blank | {"paper": True}], paper=True)
    assert paper_notes == []
    live_path = tmp_path / "live.json"
    live_notes = save_prelock_snapshot(live_path, [blank, live], paper=False)
    assert any(note.startswith("PRELOCK_MISSING") for note in live_notes)
    assert "jahmyr_gibbs" in live_notes[0]
    saved = json.loads(live_path.read_text(encoding="utf-8"))
    assert saved["paper"] is False
    assert saved["legs"][0]["displayed_odds"] == NO_EVIDENCE
    assert saved["warnings"] == live_notes


def test_dated_card_writes_a_prelock_file(tmp_path: Path) -> None:
    tickets = [[_leg("Allen", "josh_allen", "BUF", "MIA", "pass_yds", model_p=0.55)]]
    write_dated_card_files(
        tmp_path,
        "2026-12-06",
        tickets,
        "# card\n",
        "hardrock",
        paper=False,
    )
    payload = json.loads((tmp_path / "prelock_2026-12-06.json").read_text(encoding="utf-8"))
    leg = payload["legs"][0]
    assert leg["displayed_odds"] == -110
    assert leg["model_prob"] == 0.55
    assert leg["market"] == "pass_yds"
    assert leg["side"] == "more"
    assert leg["line"] == 14.5
    assert leg["paper"] is False
    assert payload["warnings"] == []


def test_retractable_roofs_stay_unknown_until_confirmed(tmp_path: Path) -> None:
    lines = ["game_id,team,opp,roof,indoor,roof_state,implied_total,spread"]
    for team in RETRACTABLE:
        roof = "closed" if team == "DAL" else "retractable"
        lines.append(f"AWY@{team},{team},AWY,{roof},true,,24,-3")
    lines.append("NYG@BUF,BUF,NYG,open,true,,22,1.5")
    lines.append("GB@MIN,MIN,GB,dome,true,,23,-2.5")
    lines.append("PHI@ARI,ARI,PHI,retractable,true,open,21,1")
    lines.append("DET@ATL,ATL,DET,retractable,true,shed,24,3")
    path = tmp_path / "environment.csv"
    path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    env = read_environment(path)
    for team in RETRACTABLE:
        if team == "ARI":
            continue
        row = env_for(env, team, "AWY")
        assert row is not None
        assert row.roof_state == "unknown"
    assert env_for(env, "ARI", "PHI").roof_state == "open"
    assert env_for(env, "BUF", "NYG").roof_state == "outdoor"
    assert env_for(env, "MIN", "GB").roof_state == "fixed_dome"
    notes = unknown_roof_warnings(env)
    assert any("AWY@DAL" in note and note.startswith("ROOF_STATE_UNKNOWN") for note in notes)
    bad = tmp_path / "bad.csv"
    bad.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="roof_state"):
        read_environment(bad)
    override = tmp_path / "roof.csv"
    override.write_text("game_id,roof_state\nAWY@DAL,closed\n", encoding="utf-8")
    updated = apply_roof_overrides(env, read_roof_overrides(override))
    assert env_for(updated, "DAL", "AWY").roof_state == "closed"
    assert env_for(env, "DAL", "AWY").roof_state == "unknown"
    assert "AWY@DAL" not in " ".join(unknown_roof_warnings(updated))


def test_resolve_roof_state_ignores_espn_indoor_on_a_retractable_venue() -> None:
    assert (
        resolve_roof_state(game_id="TEN@DAL", roof="closed", indoor=True, typed="")
        == "unknown"
    )
    assert (
        resolve_roof_state(game_id="TEN@DAL", roof="retractable", indoor=True, typed="closed")
        == "closed"
    )
    with pytest.raises(ValueError, match="roof_state"):
        resolve_roof_state(game_id="TEN@DAL", roof="retractable", indoor=True, typed="maybe")


def test_shared_leg_cap_blocks_one_line_and_warns_when_raised() -> None:
    allen = _leg("Allen", "josh_allen", "BUF", "MIA", "pass_yds", edge=0.30, line=249.5)
    barkley = _leg("Barkley", "saquon_barkley", "PHI", "ATL", "rush_yds", edge=0.20)
    hill = _leg("Hill", "tyreek_hill", "KC", "LV", "rec_yds", edge=0.05, line=40.5)
    blocked = _compose([allen, barkley, hill], 1)
    assert len(blocked) == 2
    assert {leg.line.player_key for leg in blocked[1]} == {"tyreek_hill"}
    assert shared_leg_warnings(blocked, 1) == []
    allowed = _compose([allen, barkley, hill], 2)
    # The 1-leg copy of Allen inside the 2-leg ticket is a strict subset.
    assert {leg.line.player_key for leg in allowed[1]} == {"tyreek_hill"}
    assert shared_leg_warnings(allowed, 2) == []
    manual = [[allen, barkley], [allen, hill]]
    warnings = shared_leg_warnings(manual, 2)
    assert len(warnings) == 1
    assert warnings[0].startswith("SHARED_LEG_CORRELATION")
    assert "josh_allen pass_yds more 249.5" in warnings[0]
    other_line = _leg(
        "Allen", "josh_allen", "BUF", "MIA", "pass_yds", edge=0.28, line=199.5
    )
    split = _compose([allen, other_line, barkley, hill], 1)
    second = split[1][0]
    assert second.line.player_key == "josh_allen"
    assert second.line.line == 199.5
    assert shared_leg_warnings(split, 1) == []


def test_q4_rb_role_floor_drops_a_return_only_back() -> None:
    assert q4_rb_role_eligible(
        bucket="q4_clock_kill", snap_share=None, offensive_touches=None
    ) is False
    assert q4_rb_role_eligible(
        bucket="q4_checkdown", snap_share=0.14, offensive_touches=1.0
    ) is False
    assert q4_rb_role_eligible(
        bucket="q4_clock_kill", snap_share=0.15, offensive_touches=None
    ) is True
    assert q4_rb_role_eligible(
        bucket="q4_checkdown", snap_share=None, offensive_touches=2.0
    ) is True
    assert q4_rb_role_eligible(
        bucket="full_game", snap_share=None, offensive_touches=None
    ) is True
    rows = [
        {"player": "Returner", "bucket": "q4_clock_kill", "snap_share": "0", "offensive_touches": "0"},
        {"player": "Back", "thesis_bucket": "q4_checkdown", "offensive_touches": "3"},
        {"player": "Other", "bucket": "red_zone"},
    ]
    kept, dropped = filter_q4_rb_candidates(rows)
    assert [row["player"] for row in kept] == ["Back", "Other"]
    assert [row["player"] for row in dropped] == ["Returner"]


def test_compose_writes_prelock_and_warns_on_an_unknown_roof(tmp_path: Path) -> None:
    lines = tmp_path / "lines.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,captured_at,injury_status,book_over,book_under,leg_odds\n"
        "s,hardrock,Josh Allen,josh_allen,BUF,MIA,pass_yds,249.5,more,"
        "standard,,,-110,-110,-110\n"
        "s,hardrock,Saquon Barkley,saquon_barkley,PHI,ATL,rush_yds,89.5,more,"
        "standard,,,-110,-110,-110\n",
        encoding="utf-8",
    )
    env = tmp_path / "environment.csv"
    env.write_text(
        "game_id,team,opp,implied_total,spread,roof,indoor,roof_state\n"
        "DET@ATL,ATL,DET,24,3.5,retractable,true,\n"
        "DET@ATL,DET,ATL,21,-3.5,retractable,true,\n"
        "MIA@BUF,BUF,MIA,22.5,-2.5,open,false,outdoor\n"
        "MIA@BUF,MIA,BUF,21.0,2.5,open,false,outdoor\n"
        "PHI@ATL,PHI,ATL,24.0,-3.0,open,false,outdoor\n"
        "PHI@ATL,ATL,PHI,21.0,3.0,open,false,outdoor\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"
    code = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--legs",
            "2",
            "--n-tickets",
            "1",
            "--no-roster",
            "--no-strict",
            "--environment",
            str(env),
            "--out-dir",
            str(out_dir),
        ]
    )
    assert code == 0
    payload = json.loads((out_dir / "prelock.json").read_text(encoding="utf-8"))
    assert payload["paper"] is False
    assert len(payload["legs"]) == 2
    for leg in payload["legs"]:
        for field in PRELOCK_FIELDS:
            assert field in leg
        assert leg["displayed_odds"] == -110
    assert any("DET@ATL" in note for note in payload["warnings"])
    captured = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--legs",
            "2",
            "--n-tickets",
            "1",
            "--no-roster",
            "--no-strict",
            "--environment",
            str(env),
            "--roof-override",
            str(_closed_roof(tmp_path)),
            "--paper",
            "--out-dir",
            str(tmp_path / "paper-out"),
        ]
    )
    assert captured == 0
    paper = json.loads((tmp_path / "paper-out" / "prelock.json").read_text(encoding="utf-8"))
    assert paper["paper"] is True
    assert paper["warnings"] == []


def test_allegiant_is_a_fixed_dome(tmp_path: Path) -> None:
    for team in FIXED_DOMES:
        assert (
            resolve_roof_state(
                game_id=f"AWY@{team}", roof="open", indoor=False, typed=""
            )
            == "fixed_dome"
        )
        assert (
            resolve_roof_state(
                game_id=f"AWY@{team}", roof="retractable", indoor=True, typed=""
            )
            == "fixed_dome"
        )
    assert (
        resolve_roof_state(game_id="LAC@LV", roof="dome", indoor=True, typed="open")
        == "open"
    )
    path = tmp_path / "environment.csv"
    path.write_text(
        "game_id,team,opp,roof,indoor,implied_total,spread\n"
        "LAC@LV,LV,LAC,open,false,24,-3\n"
        "LAC@LV,LAC,LV,open,false,21,3\n",
        encoding="utf-8",
    )
    env = read_environment(path)
    assert env_for(env, "LV", "LAC").roof_state == "fixed_dome"
    assert unknown_roof_warnings(env) == []


def test_legacy_environment_csv_derives_roof_and_merges_odds(tmp_path: Path) -> None:
    env_path = tmp_path / "environment.csv"
    env_path.write_text(
        "game_id,team,opp,implied_total,spread,roof\n"
        "LAC@LV,LV,LAC,,,dome\n"
        "LAC@LV,LAC,LV,,,\n"
        "DET@ATL,ATL,DET,22.5,-3,retractable\n"
        "DET@ATL,DET,ATL,,,retractable\n"
        "GB@MIN,MIN,GB,,,dome\n"
        "JAX@TEN,JAX,TEN,,,open\n",
        encoding="utf-8",
    )
    odds_path = tmp_path / "environment_odds_2026-12-13.csv"
    odds_path.write_text(
        "team,opp,spread,implied_total\n"
        "LV,LAC,-3.5,24\n"
        "LAC,LV,3.5,21\n"
        "ATL,DET,-9,30\n"
        "DET,ATL,3.5,21\n"
        "MIN,GB,-2.5,23.5\n"
        "JAC,TEN,4,19.5\n",
        encoding="utf-8",
    )
    bare = read_environment(env_path)
    assert env_for(bare, "LV", "LAC").roof_state == "fixed_dome"
    assert env_for(bare, "MIN", "GB").roof_state == "fixed_dome"
    assert env_for(bare, "ATL", "DET").roof_state == "unknown"
    assert env_for(bare, "LV", "LAC").implied_total is None
    assert env_for(bare, "ATL", "DET").spread == -3
    assert discover_environment_odds(env_path) == odds_path
    filled = fill_environment_from_odds_csv(bare, discover_environment_odds(env_path))
    assert env_for(filled, "LV", "LAC").spread == -3.5
    assert env_for(filled, "LV", "LAC").implied_total == 24
    assert env_for(filled, "LAC", "LV").implied_total == 21
    assert env_for(filled, "DET", "ATL").spread == 3.5
    assert env_for(filled, "DET", "ATL").implied_total == 21
    assert env_for(filled, "ATL", "DET").spread == -3
    assert env_for(filled, "ATL", "DET").implied_total == 22.5
    assert env_for(filled, "JAX", "TEN").spread == 4
    assert env_for(filled, "JAX", "TEN").implied_total == 19.5
    flagged = tmp_path / "flagged"
    flagged.mkdir()
    flagged_env = flagged / "environment.csv"
    flagged_env.write_text(env_path.read_text(encoding="utf-8"), encoding="utf-8")
    explicit = flagged / "desk_odds.csv"
    explicit.write_text(odds_path.read_text(encoding="utf-8"), encoding="utf-8")
    merged = merge_environment_odds(flagged_env, explicit)
    assert env_for(merged, "LV", "LAC").roof_state == "fixed_dome"
    assert env_for(merged, "LV", "LAC").implied_total == 24
    assert env_for(merged, "ATL", "DET").spread == -3
    crowded = tmp_path / "crowded"
    crowded.mkdir()
    (crowded / "environment.csv").write_text(
        env_path.read_text(encoding="utf-8"), encoding="utf-8"
    )
    (crowded / "environment_odds_a.csv").write_text("team,opp\n", encoding="utf-8")
    (crowded / "environment_odds_b.csv").write_text("team,opp\n", encoding="utf-8")
    assert discover_environment_odds(crowded / "environment.csv") is None


def test_live_strict_caps_legs_and_blocks_juice(tmp_path: Path) -> None:
    assert cap_live_slip_sizes([1, 2, 3, 4], overridden=False) == [1, 2]
    assert cap_live_slip_sizes([3, 4], overridden=False) == [2]
    assert cap_live_slip_sizes([1, 2, 3, 4], overridden=True) == [1, 2, 3, 4]
    quarter = _leg("Q4", "q4", "MIA", "LV", "receptions_q4", line=0.5, model_p=0.6)
    total = _leg("Q3", "q3", "PHI", "ATL", "total_q3", line=9.5, model_p=0.6)
    light = _leg("Light", "light", "BUF", "MIA", "pass_yds", model_p=0.55)
    at_cap = _leg(
        "Cap", "cap", "KC", "DEN", "rush_yds", line=70.5, leg_odds=-125, model_p=0.4
    )
    plus = _leg(
        "Plus", "plus", "NO", "TB", "rec_yds", line=40.5, leg_odds=150, model_p=0.4
    )
    heavy = _leg(
        "Heavy", "heavy", "MIN", "GB", "pass_yds", line=199.5, leg_odds=-140, model_p=0.40
    )
    missing_model = _leg(
        "Blank",
        "blank",
        "DET",
        "CHI",
        "rush_yds",
        line=60.5,
        leg_odds=-200,
        model_p=None,
    )
    cleared = _leg(
        "Clear",
        "clear",
        "SEA",
        "SF",
        "rec_yds",
        line=55.5,
        leg_odds=-140,
        model_p=0.80,
    )
    unpriced = _leg(
        "Open", "open", "DAL", "NYG", "pass_yds", line=220.5, leg_odds=None, model_p=0.6
    )
    kept, dropped = filter_live_card_legs(
        [quarter, total, light, at_cap, plus, heavy, missing_model, cleared, unpriced]
    )
    assert [leg.line.player_key for leg in kept] == [
        "light",
        "cap",
        "plus",
        "clear",
        "open",
    ]
    assert [(leg.line.player_key, reason) for leg, reason in dropped] == [
        ("q4", "banned-quarter"),
        ("q3", "banned-quarter"),
        ("heavy", "live-juice"),
        ("blank", "live-juice"),
    ]
    allowed, allowed_drops = filter_live_card_legs([quarter, total], allow_quarter=True)
    assert [leg.line.player_key for leg, _reason in allowed_drops] == ["q4", "q3"]
    assert allowed == []
    gap = live_odds_gaps([[unpriced]])
    assert gap == ["LIVE_ODDS_REQUIRED open pass_yds more 220.5"]
    with pytest.raises(ValueError, match="LIVE_ODDS_REQUIRED"):
        write_dated_card_files(
            tmp_path,
            "2026-12-13",
            [[unpriced]],
            "# card\n",
            "hardrock",
            require_odds=True,
        )
    assert not (tmp_path / "prelock_2026-12-13.json").exists()
    write_dated_card_files(
        tmp_path,
        "2026-12-13",
        [[unpriced]],
        "# card\n",
        "hardrock",
        require_odds=False,
    )
    payload = json.loads((tmp_path / "prelock_2026-12-13.json").read_text(encoding="utf-8"))
    assert payload["legs"][0]["displayed_odds"] == NO_EVIDENCE


def test_live_card_drops_quarter_and_heavy_juice(tmp_path: Path, capsys) -> None:
    lines = tmp_path / "lines.csv"
    lines.write_text(
        "slate_id,platform,player_name,player_key,team,opp,stat_type,line,side,"
        "line_type,book_over,book_under,leg_odds,fair_p\n"
        "s,hardrock,Full Pass,full_pass,BUF,MIA,pass_yds,249.5,more,standard,"
        "-110,-110,-110,0.58\n"
        "s,hardrock,Full Rush,full_rush,PHI,ATL,rush_yds,80.5,more,standard,"
        "-110,-110,-110,0.57\n"
        "s,hardrock,Late Catch,late_catch,MIA,LV,receptions_q4,0.5,more,standard,"
        "-110,-110,-110,0.60\n"
        "s,hardrock,Third Total,third_total,KC,DEN,total_q3,9.5,less,standard,"
        "-110,-110,-110,0.60\n"
        "s,hardrock,Heavy Pass,heavy_pass,MIN,GB,pass_yds,199.5,more,standard,"
        "-140,-140,-140,0.40\n",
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
            "--out-dir",
            str(out_dir),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "live-market-excluded (receptions_q4,total_q3)" in out
    assert "live-juice pass_yds" in out
    payload = json.loads((out_dir / "prelock.json").read_text(encoding="utf-8"))
    assert payload["paper"] is False
    assert len(payload["legs"]) == 2
    assert {leg["market"] for leg in payload["legs"]} == {"pass_yds", "rush_yds"}
    assert all(leg["displayed_odds"] == -110 for leg in payload["legs"])
    paper_code = main(
        [
            "compose",
            "--lines",
            str(lines),
            "--legs",
            "2",
            "--n-tickets",
            "1",
            "--no-roster",
            "--no-strict",
            "--paper",
            "--markets",
            "receptions_q4,rush_yds",
            "--out-dir",
            str(tmp_path / "paper"),
        ]
    )
    paper_captured = capsys.readouterr()
    assert paper_code == 2
    assert "BANNED_QUARTER_PROP" in paper_captured.err
    assert not (tmp_path / "paper" / "prelock.json").exists()


def _closed_roof(folder: Path) -> Path:
    path = folder / "roof_override.csv"
    path.write_text("game_id,team,opp,roof_state\nDET@ATL,ATL,DET,closed\n", encoding="utf-8")
    return path
