"""Week 13 paper card. No book is opened. Cash stake stays 0."""

import json

import pytest

from ceminiparlays.week13_paper import (
    HOLD_PASS_PLAYERS,
    MODE,
    PRICE_FLAG,
    REAL_STAKE,
    PaperCardError,
    build_card,
    grade_paper,
    half_line_below,
    write_card,
)
from ceminiparlays.names import loose_name

HOLD = {loose_name(name) for name in HOLD_PASS_PLAYERS}
PASS_MARKETS = {"pass_yds", "pass_yds_q4", "interceptions"}
BLOWOUT_RUSH = {loose_name(name) for name in ("James Cook III", "Jonah Coleman", "RJ Harvey")}


def test_half_line_steps_off_an_integer() -> None:
    assert half_line_below(271.60, 25) == 246.5
    assert half_line_below(258.50, 40) == 218.5
    assert half_line_below(246.71, 40) == 206.5
    assert half_line_below(56.80, 10) == 46.5
    assert half_line_below(26.44, 5) == 20.5
    assert half_line_below(14.73, 5) == 9.5
    assert half_line_below(17.44, 5) == 11.5
    assert half_line_below(15.0, 5) == 9.5
    assert half_line_below(13.5, 5) == 8.5
    assert half_line_below(12.44, 5) == 6.5
    assert half_line_below(216.25, 25) == 190.5
    assert half_line_below(309.50, 40) == 269.5
    assert half_line_below(262.40, 25) == 236.5
    assert half_line_below(185.10, 25) == 159.5


def test_locked_card_keeps_the_week13_gates() -> None:
    card = build_card()
    rows = card["rows"]
    pending = card["pending"]
    excluded = set(card["excluded_names"])
    assert loose_name("Isiah Pacheco") in excluded
    assert loose_name("Dyami Brown") in excluded
    assert loose_name("Tyrone Tracy Jr.") in excluded

    parlays: dict[str, list[dict[str, str]]] = {}
    seen: dict[str, dict[str, str]] = {}
    for row in rows:
        assert row["mode"] == MODE
        assert row["ticket_stake_usd"] == REAL_STAKE
        assert row["real_stake_usd"] == REAL_STAKE
        assert row["paper_units"] == "1.0"
        assert row["book_american_odds"] == ""
        assert row["price_source_or_flag"] == PRICE_FLAG
        assert row["model_prob"] == ""
        assert row["leg_model_prob"] == ""
        assert row["tax_adj_ev"] == ""
        assert row["line"] == row["target_line"]
        assert row["player"] == row["player_name"]
        assert row["market"] != "first_td"
        assert "+" not in row["price_source_or_flag"]
        key = loose_name(row["player"])
        assert key not in excluded
        assert not (key in HOLD and row["market"] in PASS_MARKETS)
        if row["market"] == "rush_yds_q4":
            assert key not in BLOWOUT_RUSH
            assert row["team"] not in {"DEN", "BUF"}
        if row["ledger_role"] == "parlay":
            parlays.setdefault(row["ticket_id"], []).append(row)
        seen[row["leg_id"]] = row

    assert len(parlays) == 5
    assert {len(group) for group in parlays.values()} <= {2, 3, 4}
    assert all(2 <= len(group) <= 4 for group in parlays.values())
    assert len(seen) == 18
    gibbs = [row for row in rows if row["leg_id"] == "L03"]
    assert len(gibbs) == 2
    assert {row["ticket_id"] for row in gibbs} == {"PT13-1", "PT13-3"}

    expect = {
        "L01": ("46.5", "10", "scheme"),
        "L02": ("246.5", "25", "scheme"),
        "L03": ("20.5", "5", "q4_clock_kill"),
        "L04": ("218.5", "40", "scheme"),
        "L05": ("0.5", "0", "q4_checkdown"),
        "L08": ("11.5", "5", "q4_clock_kill"),
        "L09": ("9.5", "5", "q4_clock_kill"),
        "L10": ("8.45", "0", "total_q3"),
        "L11": ("8.86", "0", "total_q3"),
        "L12": ("9.5", "5", "q4_clock_kill"),
        "L13": ("8.5", "5", "q4_clock_kill"),
        "L14": ("6.5", "5", "q4_clock_kill"),
        "L17": ("206.5", "40", "scheme"),
        "L18": ("9.05", "0", "total_q3"),
    }
    for leg_id, (line, drop, bucket) in expect.items():
        row = seen[leg_id]
        assert row["line"] == line
        assert row["threshold_drop"] == drop
        assert row["thesis_bucket"] == bucket

    goff = seen["L02"]
    assert goff["t90_flag"] == "roof"
    assert "No wind fade" in goff["t90_dependencies"]
    assert goff["threshold_drop"] == "25"
    lawrence = seen["L04"]
    assert lawrence["t90_flag"] == "weather"
    assert lawrence["threshold_drop"] == "40"
    for leg_id in ("L05", "L12", "L14", "L16", "L18"):
        assert seen[leg_id]["t90_flag"] == "weather"
    for leg_id in ("L07", "L11", "L13"):
        note = seen[leg_id]["t90_dependencies"]
        assert "dome" in note.lower()
        assert "No wind fade" in note
    assert seen["L14"]["team"] == "WAS"
    assert seen["L14"]["game_id"] == "2026_13_WAS_TEN"
    assert "Do not multiply" in seen["L02"]["same_game_stack"]
    scheme_gibbs = next(row for row in gibbs if row["ticket_id"] == "PT13-1")
    clock_gibbs = next(row for row in gibbs if row["ticket_id"] == "PT13-3")
    assert "Do not multiply" in scheme_gibbs["same_game_stack"]
    assert clock_gibbs["same_game_stack"] == ""
    assert seen["L05"]["model_prob_source"] == "PACKET_POISSON_Q4_REC_NOT_A_BOOK_PRICE"
    assert seen["L01"]["model_prob_source"] == "NO_EVIDENCE_NO_BOOK_AND_NO_VARIANCE"
    assert {row["ticket_id"] for row in rows if row["ledger_role"] == "candidate"} == {
        "CAND-L15",
        "CAND-L16",
        "CAND-L17",
        "CAND-L18",
    }

    pending_names = {loose_name(row["player"]) for row in pending}
    assert pending_names == HOLD
    assert len(pending) == 12
    for row in pending:
        assert row["ticket_id"] == "PENDING_T90_INACTIVES"
        assert row["paper_units"] == "0"
        assert row["real_stake_usd"] == REAL_STAKE
        assert row["book_american_odds"] == ""
        if row["market"] == "pass_yds":
            assert row["line"]
            assert row["price_source_or_flag"] == PRICE_FLAG
        else:
            assert row["line"] == ""
            assert row["price_source_or_flag"] == "NO_PACKET_PLAYER_RATE"
    locked_ids = {row["ticket_id"] for row in rows}
    assert "PENDING_T90_INACTIVES" not in locked_ids


def test_write_card_keeps_cash_out_of_the_json(tmp_path) -> None:
    written = write_card(build_card(), tmp_path)
    names = {path.name for path in written}
    assert "paper_tickets_2026-12-06.json" in names
    payload = json.loads((tmp_path / "paper_tickets_2026-12-06.json").read_text())
    assert payload["mode"] == MODE
    assert payload["real_stake_usd"] == 0.0
    assert payload["paper_units_per_ticket"] == 1.0
    assert "monday_grade_command" in payload
    assert payload["pending_t90_inactives"]
    text = (tmp_path / "paper_tickets_2026-12-06.md").read_text()
    assert "python -m ceminiparlays.week13_paper grade" in text
    assert "PAPER_TEST" in text


def test_default_write_copies_the_slate_once(tmp_path, monkeypatch) -> None:
    out = tmp_path / "config"
    slate = tmp_path / "slate"
    monkeypatch.setattr("ceminiparlays.week13_paper.OUT_DIR", out)
    monkeypatch.setattr("ceminiparlays.week13_paper.SLATE_DIR", slate)
    written = write_card(build_card())
    assert len(written) == 10
    assert (out / "paper_tickets_2026-12-06.csv").is_file()
    assert (out / "prelock_2026-12-06.json").is_file()
    assert (slate / "pending_t90_2026-12-06.csv").is_file()
    assert (slate / "paper_tickets_2026-12-06.md").is_file()
    assert (slate / "prelock_2026-12-06.json").is_file()


def _rush(row: dict[str, str], yards: float, quarter: int = 4) -> dict:
    return {
        "game_id": row["game_id"],
        "qtr": quarter,
        "posteam": row["team"],
        "defteam": row["opp"],
        "rusher_player_id": row["gsis_id"],
        "rusher_player_name": "J.Gibbs",
        "rushing_yards": yards,
    }


def _leg(rows: list[dict[str, str]], leg_id: str, ticket_id: str | None = None) -> dict[str, str]:
    hits = [
        row
        for row in rows
        if row["leg_id"] == leg_id and (ticket_id is None or row["ticket_id"] == ticket_id)
    ]
    assert len(hits) == 1
    return hits[0]


def test_grade_scores_hits_without_cash() -> None:
    card = build_card()
    rows = card["rows"]
    sampson = _leg(rows, "L05")
    hubbard = _leg(rows, "L07")
    gibbs = _leg(rows, "L03", "PT13-3")
    total = _leg(rows, "L10")
    missing = _leg(rows, "L14")
    candidate = _leg(rows, "L18")
    voided = dict(hubbard)
    voided["player"] = "Zed Nobody"
    voided["player_name"] = "Zed Nobody"
    voided["gsis_id"] = "00-0099999"
    voided["leg_id"] = "L99"
    pushed = dict(gibbs)
    pushed["line"] = "10"
    pushed["target_line"] = "10"
    pushed["ticket_id"] = "PT13-9"
    pushed["leg_id"] = "L90"
    pushed["leg_num"] = "1"
    pushed["gsis_id"] = "00-0088888"
    pushed["player"] = "Push Runner"
    pushed["player_name"] = "Push Runner"

    catch = {
        "game_id": sampson["game_id"],
        "qtr": 4,
        "posteam": sampson["team"],
        "defteam": sampson["opp"],
        "receiver_player_id": sampson["gsis_id"],
        "receiver_player_name": "D.Sampson",
        "complete_pass": 1,
        "receiving_yards": 6,
    }
    other_q4 = {
        "game_id": hubbard["game_id"],
        "qtr": 4,
        "posteam": "MIN",
        "defteam": "CAR",
        "rusher_player_id": "00-0011111",
        "rusher_player_name": "A.Jones",
        "rushing_yards": 4,
    }
    hubbard_q1 = {
        "game_id": hubbard["game_id"],
        "qtr": 1,
        "posteam": hubbard["team"],
        "defteam": hubbard["opp"],
        "rusher_player_id": hubbard["gsis_id"],
        "rusher_player_name": "C.Hubbard",
        "rushing_yards": 3,
    }
    field_goal = {
        "game_id": total["game_id"],
        "qtr": 3,
        "posteam": "PHI",
        "defteam": "ARI",
        "field_goal_result": "made",
    }
    plays = [
        catch,
        other_q4,
        hubbard_q1,
        _rush(gibbs, 21),
        _rush(pushed, 10),
        field_goal,
    ]
    report = grade_paper(
        [sampson, hubbard, gibbs, total, missing, voided, pushed, candidate],
        plays,
    )
    by_id = {item["leg_id"]: item for item in report["legs"]}
    assert by_id["L05"]["result"] == "win"
    assert by_id["L05"]["actual"] == 1
    assert by_id["L07"]["result"] == "loss"
    assert by_id["L07"]["actual"] == 0
    assert by_id["L03"]["result"] == "win"
    assert by_id["L10"]["result"] == "win"
    assert by_id["L10"]["actual"] == 3
    assert by_id["L14"]["result"] == "ungraded"
    assert by_id["L99"]["result"] == "void"
    assert by_id["L90"]["result"] == "push"
    assert report["cash_stake_usd"] == 0.0
    assert report["cash_pnl_usd"] == 0.0
    tickets = {item["ticket_id"]: item for item in report["parlay_tickets"]}
    assert "CAND-L18" not in tickets
    assert tickets["PT13-2"]["result"] == "loss"
    assert tickets["PT13-2"]["unit_pnl"] == "UNPRICED_NO_BOOK_ODDS"
    assert tickets["PT13-3"]["result"] == "win"
    assert tickets["PT13-4"]["result"] == "win"
    assert tickets["PT13-5"]["result"] == "ungraded"
    assert tickets["PT13-9"]["result"] == "push"
    assert report["parlay_hit_rate"] == pytest.approx(2 / 3)
    assert report["buckets"]["q4_checkdown"]["win"] == 1
    assert report["buckets"]["q4_checkdown"]["loss"] == 1
    assert report["buckets"]["total_q3"]["ungraded"] == 1

    pending = card["pending"][:1]
    mixed = grade_paper([sampson, pending[0]], [catch])
    assert all(item["ticket_id"] != "PENDING_T90_INACTIVES" for item in mixed["parlay_tickets"])
    assert mixed["parlay_hit_rate"] == 1.0

    with pytest.raises(PaperCardError):
        grade_paper([{**sampson, "mode": "CASH"}], [])
