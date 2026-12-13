"""Week 13 Sunday paper-test card. Real stake is $0. No book is opened.

The card prices target lines from the Sunday packet and from the local
play-by-play snapshot. It does not invent an American price. A missing book
quote is ``TARGET_LINE_NO_BOOK_QUOTE``. Monday grading uses play-by-play.
It does not read a sportsbook history.

Build::

    python -m ceminiparlays.week13_paper build

Grade after the games::

    python -m ceminiparlays.week13_paper grade \\
      --ledger config/week13/paper_tickets_2026-12-06.csv \\
      --pbp /path/to/pbp_with_week_13.parquet \\
      --out runs/2026-12-06-wk13-sunday/paper_grade.json
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import shutil
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ceminiparlays.grade_card import (
    _player_in_game,
    _quarter,
    _result,
    _same_game,
    actual_stat,
)
from ceminiparlays.names import AliasRequiredError, loose_name
from ceminiparlays.prelock import prelock_record_from_mapping, save_prelock_snapshot
from ceminiparlays.resources import REPO_ROOT
from ceminiparlays.roster import normalize_team

SLATE_ID = "2026-12-06-wk13-sunday"
SLATE_DAY = "2026-12-06"
SEASON = 2026
WEEK = 13
MODE = "PAPER_TEST"
PRICE_FLAG = "TARGET_LINE_NO_BOOK_QUOTE"
NO_RATE = "NO_PACKET_PLAYER_RATE"
REAL_STAKE = "0.00"
PAPER_UNITS = "1.0"
ET = ZoneInfo("America/New_York")

SOURCE = REPO_ROOT / "config" / "week13" / "source"
OUT_DIR = REPO_ROOT / "config" / "week13"
SLATE_DIR = REPO_ROOT / "parlays-slate" / SLATE_DAY

PASS_MARKETS = frozenset({"pass_yds", "pass_yds_q4", "interceptions"})
HOLD_QUARTERBACKS = frozenset(
    {
        "michael penix jr",
        "joe burrow",
        "brock purdy",
        "justin herbert",
    }
)
BLOWOUT_RUSH_Q4 = frozenset({"james cook iii", "jonah coleman", "rj harvey"})
QB_PASS_OK = frozenset({"CONFIRMED", "CONFIRMED_CLUB_NEWS"})
QUARTER = {
    "receptions_q4": 4,
    "rec_yds_q4": 4,
    "rush_yds_q4": 4,
    "pass_yds_q4": 4,
    "total_q3": 3,
}

COLUMNS = (
    "slate_id",
    "ticket_id",
    "leg_id",
    "leg_num",
    "ledger_role",
    "mode",
    "game_id",
    "packet_game",
    "kick_et",
    "player",
    "player_name",
    "gsis_id",
    "team",
    "opp",
    "position",
    "market",
    "side",
    "line",
    "target_line",
    "book_american_odds",
    "price_source_or_flag",
    "threshold_basis",
    "threshold_mean",
    "threshold_drop",
    "model_prob",
    "model_prob_source",
    "leg_model_prob",
    "tax_adj_ev",
    "ticket_stake_usd",
    "real_stake_usd",
    "paper_units",
    "thesis_bucket",
    "ticket_thesis",
    "tier",
    "t90_flag",
    "t90_dependencies",
    "same_game_stack",
    "review_note",
    "packet_poisson_p",
)


class PaperCardError(ValueError):
    """A paper leg breaks a Week 13 gate. The card is not written."""


@dataclass(frozen=True)
class LegSpec:
    """One graded candidate. ``seats`` are (ticket id, leg number, ticket thesis)."""

    leg_id: str
    player: str
    market: str
    side: str
    bucket: str
    seats: tuple[tuple[str, int, str], ...]


# Seats are the card. Rates and lines come from the source CSVs.
LEG_SPECS: tuple[LegSpec, ...] = (
    LegSpec("L01", "Christian McCaffrey", "rush_yds", "over", "scheme", (("PT13-1", 1, "scheme"),)),
    LegSpec("L02", "Jared Goff", "pass_yds", "over", "scheme", (("PT13-1", 2, "scheme"),)),
    LegSpec(
        "L03",
        "Jahmyr Gibbs",
        "rush_yds_q4",
        "over",
        "q4_clock_kill",
        (("PT13-1", 3, "scheme"), ("PT13-3", 1, "q4_clock_kill")),
    ),
    LegSpec(
        "L04",
        "Trevor Lawrence",
        "pass_yds",
        "over",
        "scheme",
        (("PT13-1", 4, "scheme"),),
    ),
    LegSpec(
        "L05",
        "Dylan Sampson",
        "receptions_q4",
        "over",
        "q4_checkdown",
        (("PT13-2", 1, "q4_checkdown"),),
    ),
    LegSpec(
        "L06",
        "Devin Singletary",
        "receptions_q4",
        "over",
        "q4_checkdown",
        (("PT13-2", 2, "q4_checkdown"),),
    ),
    LegSpec(
        "L07",
        "Chuba Hubbard",
        "receptions_q4",
        "over",
        "q4_checkdown",
        (("PT13-2", 3, "q4_checkdown"),),
    ),
    LegSpec(
        "L08",
        "Bucky Irving",
        "rush_yds_q4",
        "over",
        "q4_clock_kill",
        (("PT13-3", 2, "q4_clock_kill"),),
    ),
    LegSpec(
        "L09",
        "Christian McCaffrey",
        "rush_yds_q4",
        "over",
        "q4_clock_kill",
        (("PT13-3", 3, "q4_clock_kill"),),
    ),
    LegSpec("L10", "PHI@ARI", "total_q3", "under", "total_q3", (("PT13-4", 1, "total_q3"),)),
    LegSpec("L11", "CAR@MIN", "total_q3", "under", "total_q3", (("PT13-4", 2, "total_q3"),)),
    LegSpec(
        "L12",
        "D'Andre Swift",
        "rush_yds_q4",
        "over",
        "q4_clock_kill",
        (("PT13-4", 3, "total_q3"),),
    ),
    LegSpec(
        "L13",
        "Aaron Jones Sr.",
        "rush_yds_q4",
        "over",
        "q4_clock_kill",
        (("PT13-5", 1, "q4_clock_kill"),),
    ),
    LegSpec(
        "L14",
        "Rachaad White",
        "rush_yds_q4",
        "over",
        "q4_clock_kill",
        (("PT13-5", 2, "q4_clock_kill"),),
    ),
    LegSpec("L15", "Ollie Gordon II", "receptions_q4", "over", "q4_checkdown", ()),
    LegSpec("L16", "Quinshon Judkins", "receptions_q4", "over", "q4_checkdown", ()),
    LegSpec("L17", "Caleb Williams", "pass_yds", "over", "scheme", ()),
    LegSpec("L18", "CIN@CLE", "total_q3", "under", "total_q3", ()),
)

HOLD_PASS_PLAYERS = (
    "Michael Penix Jr.",
    "Joe Burrow",
    "Brock Purdy",
    "Justin Herbert",
)


def half_line_below(mean: float, drop: float) -> float:
    """Largest half-yard at least ``drop`` under ``mean``.

    An integer yard line can push. This function steps one more half-yard
    down when the snap lands on an integer. The result is not a book line.
    """

    raw = round(mean - drop, 6)
    stepped = math.floor(raw * 2 + 1e-9) / 2
    if abs(stepped - round(stepped)) < 1e-9:
        stepped = round(stepped - 0.5, 1)
    stepped = round(float(stepped), 1)
    if stepped >= mean - 1e-9 or stepped <= 0:
        raise PaperCardError(f"step-down {stepped} is not below mean {mean}")
    return stepped


def format_line(value: float) -> str:
    """A short decimal. 246.5 stays 246.5. 8.45 stays 8.45."""

    return f"{value:.2f}".rstrip("0").rstrip(".")


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _num(text: str) -> float | None:
    token = (text or "").strip()
    if not token or token.upper() in {"NO_EVIDENCE", "SKIP"}:
        return None
    try:
        return float(token.split()[0])
    except ValueError:
        return None


def _one(rows: list[dict[str, str]], column: str, name: str) -> dict[str, str]:
    hits = [row for row in rows if loose_name(row.get(column, "")) == loose_name(name)]
    if len(hits) != 1:
        raise PaperCardError(f"{name} matched {len(hits)} rows in {column}")
    return hits[0]


def _games(weather: list[dict[str, str]]) -> list[dict[str, object]]:
    games: list[dict[str, object]] = []
    for row in weather:
        away_raw, home_raw = [part.strip() for part in row["game"].split("@")]
        away = normalize_team(away_raw)
        home = normalize_team(home_raw)
        kick_parts = row["kick"].split()
        games.append(
            {
                "packet_game": f"{away_raw}@{home_raw}".replace(" ", ""),
                "away": away,
                "home": home,
                "game_id": f"{SEASON}_{WEEK:02d}_{away}_{home}",
                "kick_et": " ".join(kick_parts[2:]),
                "roof": row["roof"].strip().lower(),
                "wind": _num(row["NWS wind"]),
                "gust": _num(row["NWS gust mph"]),
                "pop": _num(row["NWS POP"]),
            }
        )
    return games


def _find_game(games: list[dict[str, object]], left: str, right: str) -> dict[str, object]:
    sides = {normalize_team(left), normalize_team(right)}
    hits = [game for game in games if {game["away"], game["home"]} == sides]
    if len(hits) != 1:
        raise PaperCardError(f"no single game for {left} and {right}")
    return hits[0]


def _exclude_names(
    scratches: list[dict[str, str]],
    excluded_rbs: list[dict[str, str]],
    status_rows: list[dict[str, str]],
) -> set[str]:
    names: set[str] = set()
    for row in scratches:
        if row.get("hard exclude", "").strip().upper() == "YES":
            names.add(loose_name(row["player"]))
    for row in excluded_rbs:
        reason = row.get("reason", "").upper()
        if "HARD_EXCLUDE" in reason or "PRACTICE_SQUAD" in reason:
            names.add(loose_name(row["rb"]))
    for row in status_rows:
        if row["action"].strip() == "hard_exclude":
            names.add(loose_name(row["player"]))
    return names


def _pass_drop(game: dict[str, object]) -> tuple[float, str]:
    """Yard drop under the weeks 1-11 mean. DET@ATL does not take a wind fade."""

    if game["packet_game"] == "DET@ATL":
        return 25.0, (
            "DET@ATL roof is NO_EVIDENCE. Confirm the roof on Sunday. "
            "No wind fade is applied. NWS wind stays a review note only."
        )
    wind = float(game["wind"] or 0)
    pop = float(game["pop"] or 0)
    if game["roof"] == "dome":
        return 25.0, "Dome. No wind fade."
    if wind >= 10 or pop >= 80:
        return 40.0, (
            f"Open air. Wind {game['wind']} mph, gust {game['gust']}, "
            f"POP {game['pop']}%. A 40-yard step-down is the target. "
            "This is a review note. The leg stays. It is not a deep main-line over."
        )
    return 25.0, "none"


def _weather_note(game: dict[str, object], market: str) -> tuple[str, str]:
    """Return ``(t90_flag, dependency text)`` for a non-pass leg."""

    roof = str(game["roof"])
    packet = str(game["packet_game"])
    if roof == "dome":
        return "none", f"{packet} is a dome. No wind fade."
    if roof == "retractable":
        return "roof", (
            f"{packet} roof is NO_EVIDENCE. Confirm the roof on Sunday. "
            "No wind fade is applied."
        )
    wind = float(game["wind"] or 0)
    pop = float(game["pop"] or 0)
    if wind >= 10 or pop >= 80:
        extra = ""
        if packet == "WSH@TEN":
            extra = " No deep passing over is used in WSH@TEN."
        return "weather", (
            f"{packet} wind {game['wind']} mph, gust {game['gust']}, "
            f"POP {game['pop']}%. Review note. The {market} leg stays.{extra}"
        )
    return "none", "none"


def _clock_kill_ok(spread: float) -> bool:
    return -7.5 <= spread <= -3.0


def _block_reason(
    *,
    player: str,
    market: str,
    side: str,
    bucket: str,
    excluded: set[str],
    q4: dict[str, str] | None,
    starter: dict[str, str] | None,
) -> str:
    """Empty string when the leg is allowed."""

    key = loose_name(player)
    if "@" not in player and key in excluded:
        return f"{player} is hard-excluded"
    if key in HOLD_QUARTERBACKS and market in PASS_MARKETS:
        return f"{player} {market} stays in PENDING_T90_INACTIVES"
    if market in PASS_MARKETS:
        if starter is None:
            return f"{player} has no starter row"
        status = starter.get("status", "")
        if status not in QB_PASS_OK:
            return f"{player} starter status is {status or 'blank'}"
        injury = starter.get("starter_injury_status", "")
        if injury.strip().lower() == "questionable":
            return f"{player} is Questionable. Pass legs stay off the locked card."
        if loose_name(starter.get("starter", "")) != key:
            return f"{player} is not the listed starter"
    if market == "rush_yds_q4" and side == "over":
        if key in BLOWOUT_RUSH_Q4:
            return f"{player} rush_yds_q4 OVER is blocked by BENCH_BLOWOUT_RISK"
        if q4 is None:
            return f"{player} has no Q4 row"
        spread = float(q4["spread"])
        if spread <= -8.0:
            return f"{player} rush_yds_q4 OVER blocked. Team spread is {spread}."
        tag = q4.get("q4_rec_tag", "")
        if tag == "BLOCKED_RB2_HURRYUP_FADE":
            return f"{player} is BLOCKED_RB2_HURRYUP_FADE"
        if bucket == "q4_clock_kill" and not _clock_kill_ok(spread):
            return f"{player} spread {spread} is outside COMPETITIVE_LEAD"
    if market == "receptions_q4":
        if q4 is None:
            return f"{player} has no Q4 row"
        tag = q4.get("q4_rec_tag", "")
        if tag == "BLOCKED_RB2_HURRYUP_FADE":
            return f"{player} is BLOCKED_RB2_HURRYUP_FADE"
        if tag != "TRAIL_BLOWOUT_Q4_REC_CANDIDATE":
            return f"{player} is not a TRAIL_BLOWOUT_Q4_REC_CANDIDATE"
        if side != "over":
            return "receptions_q4 on this card is OVER 0.5 only"
    return ""


def _threshold(
    spec: LegSpec,
    game: dict[str, object],
    q4: dict[str, str] | None,
    mean_row: dict[str, str] | None,
    totals: dict[str, str],
) -> dict[str, str]:
    if spec.market == "receptions_q4":
        assert q4 is not None
        mean = float(q4["q4_rec_pg"])
        poisson = f"{1.0 - math.exp(-mean):.6f}"
        return {
            "line": "0.5",
            "threshold_basis": "packet_q4_rec_pg",
            "threshold_mean": format_line(mean),
            "threshold_drop": "0",
            "packet_poisson_p": poisson,
            "price_source_or_flag": PRICE_FLAG,
        }
    if spec.market == "total_q3":
        estimate = float(totals[spec.player])
        return {
            "line": format_line(estimate),
            "threshold_basis": "packet_total_q3_estimate",
            "threshold_mean": format_line(estimate),
            "threshold_drop": "0",
            "packet_poisson_p": "",
            "price_source_or_flag": PRICE_FLAG,
        }
    if spec.market == "rush_yds_q4":
        assert q4 is not None
        mean = float(q4["q4_rush_yds_pg"])
        line = half_line_below(mean, 5.0)
        return {
            "line": format_line(line),
            "threshold_basis": "packet_q4_rush_yds_pg_stepdown_5",
            "threshold_mean": format_line(mean),
            "threshold_drop": "5",
            "packet_poisson_p": "",
            "price_source_or_flag": PRICE_FLAG,
        }
    if spec.market == "rush_yds":
        if mean_row is None:
            raise PaperCardError(f"{spec.player} has no full-game rush mean")
        mean = float(mean_row["yards_per_game"])
        line = half_line_below(mean, 10.0)
        return {
            "line": format_line(line),
            "threshold_basis": "pbp_weeks_1_11_rush_ypg_stepdown_10",
            "threshold_mean": format_line(mean),
            "threshold_drop": "10",
            "packet_poisson_p": "",
            "price_source_or_flag": PRICE_FLAG,
        }
    if spec.market == "pass_yds":
        if mean_row is None:
            raise PaperCardError(f"{spec.player} has no pass mean")
        drop, _note = _pass_drop(game)
        mean = float(mean_row["yards_per_game"])
        line = half_line_below(mean, drop)
        return {
            "line": format_line(line),
            "threshold_basis": f"pbp_weeks_1_11_pass_ypg_stepdown_{format_line(drop)}",
            "threshold_mean": format_line(mean),
            "threshold_drop": format_line(drop),
            "packet_poisson_p": "",
            "price_source_or_flag": PRICE_FLAG,
        }
    raise PaperCardError(f"unsupported market {spec.market}")


def _review(
    spec: LegSpec,
    game: dict[str, object],
    q4: dict[str, str] | None,
    flag: str,
    dependency: str,
) -> str:
    bits = [dependency] if dependency != "none" else []
    if spec.player == "Christian McCaffrey":
        bits.append(
            "Deebo Samuel Sr. is Out. Brock Purdy is Questionable. "
            "This rush leg is not a Purdy pass leg."
        )
    if spec.player == "Ollie Gordon II" and q4 is not None:
        bits.append(
            f"Q4 receptions per game is {q4['q4_rec_pg']}. "
            "That mean sits on the 0.5 line. Ledger only. "
            f"WR room: {q4['wr_room']}."
        )
    if spec.player == "Quinshon Judkins":
        bits.append("Do not pair with Dylan Sampson. Both are CLE in CIN@CLE.")
    if spec.player == "Caleb Williams":
        bits.append("Do not pair with Trevor Lawrence. Both pass in JAX@CHI.")
    if spec.player == "Dylan Sampson" and q4 is not None:
        bits.append(f"Packet Q4 receptions per game is {q4['q4_rec_pg']}.")
    if spec.player == "Devin Singletary" and q4 is not None:
        rank = q4.get("opp_rb_rec_allowed_rank", "")
        bits.append(f"SF RB receptions allowed rank is {rank}. 32 means most allowed.")
    if spec.player == "Chuba Hubbard":
        bits.append(
            "Chosen for the 3-leg checkdown ticket. "
            "Ollie Gordon II stays on the ledger because his mean sits on 0.5."
        )
    if spec.leg_id == "L03" and any(seat[0] == "PT13-1" for seat in spec.seats):
        bits.append("Also sits on the scheme ticket with Jared Goff. Same game.")
    if flag == "none" and not bits:
        return "none"
    return " ".join(bits)


def _blank_row() -> dict[str, str]:
    return {column: "" for column in COLUMNS}


def _player_side(
    spec: LegSpec,
    players: list[dict[str, str]],
    games: list[dict[str, object]],
) -> tuple[dict[str, str], dict[str, object]]:
    if spec.market == "total_q3":
        away, home = spec.player.split("@")
        game = _find_game(games, away, home)
        return (
            {
                "player": spec.player,
                "gsis_id": "",
                "team": str(game["away"]),
                "opp": str(game["home"]),
                "position": "",
            },
            game,
        )
    person = _one(players, "player", spec.player)
    game = _find_game(games, person["team"], person["opp"])
    return (
        {
            "player": spec.player,
            "gsis_id": person["gsis_id"],
            "team": normalize_team(person["team"]),
            "opp": normalize_team(person["opp"]),
            "position": person["position"],
        },
        game,
    )


def build_card(source: Path | None = None) -> dict[str, object]:
    """Build the locked paper rows and the T-90 queue. Write nothing."""

    root = source or SOURCE
    weather = read_rows(root / "weather_2026-12-06.csv")
    games = _games(weather)
    q4_rows = read_rows(root / "q4_rb_checkdown_2026-12-06.csv")
    starters = read_rows(root / "qb_starters_2026-12-06.csv")
    means = read_rows(root / "player_means_weeks_1_11.csv")
    players = read_rows(root / "players_2026-12-06.csv")
    totals = {
        row["game"]: row["estimate"]
        for row in read_rows(root / "total_q3_2026-12-06.csv")
    }
    excluded = _exclude_names(
        read_rows(root / "scratches_skill_2026-12-06.csv"),
        read_rows(root / "excluded_rbs_2026-12-06.csv"),
        read_rows(root / "status_525pm_2026-12-06.csv"),
    )
    rows: list[dict[str, str]] = []
    for spec in LEG_SPECS:
        person, game = _player_side(spec, players, games)
        q4 = None
        starter = None
        mean_row = None
        if spec.market != "total_q3":
            if person["position"] == "RB":
                q4 = _one(q4_rows, "rb", spec.player)
            if spec.market in PASS_MARKETS or person["position"] == "QB":
                starter = _one(starters, "starter", spec.player)
            mean_hits = [
                row
                for row in means
                if loose_name(row["player"]) == loose_name(spec.player)
                and row["stat"] == spec.market
            ]
            mean_row = mean_hits[0] if mean_hits else None
        reason = _block_reason(
            player=spec.player,
            market=spec.market,
            side=spec.side,
            bucket=spec.bucket,
            excluded=excluded,
            q4=q4,
            starter=starter,
        )
        if reason:
            raise PaperCardError(reason)
        priced = _threshold(spec, game, q4, mean_row, totals)
        if spec.market == "pass_yds":
            _drop, dependency = _pass_drop(game)
            flag = "roof" if game["packet_game"] == "DET@ATL" else "weather"
            if dependency == "none":
                flag = "none"
            if "Dome" in dependency:
                flag = "none"
        else:
            flag, dependency = _weather_note(game, spec.market)
        review = _review(spec, game, q4, flag, dependency)
        seats = spec.seats or ((f"CAND-{spec.leg_id}", 1, spec.bucket),)
        role = "parlay" if spec.seats else "candidate"
        for ticket_id, leg_num, ticket_thesis in seats:
            row = _blank_row()
            stack = ""
            if ticket_id == "PT13-1" and spec.leg_id in {"L02", "L03"}:
                stack = (
                    "DET@ATL Jared Goff pass_yds and Jahmyr Gibbs rush_yds_q4. "
                    "Do not multiply independent leg odds. No book price was captured."
                )
            row.update(
                {
                    "slate_id": SLATE_ID,
                    "ticket_id": ticket_id,
                    "leg_id": spec.leg_id,
                    "leg_num": str(leg_num),
                    "ledger_role": role,
                    "mode": MODE,
                    "game_id": str(game["game_id"]),
                    "packet_game": str(game["packet_game"]),
                    "kick_et": str(game["kick_et"]),
                    "player": person["player"],
                    "player_name": person["player"],
                    "gsis_id": person["gsis_id"],
                    "team": person["team"],
                    "opp": person["opp"],
                    "position": person["position"],
                    "market": spec.market,
                    "side": spec.side,
                    "line": priced["line"],
                    "target_line": priced["line"],
                    "book_american_odds": "",
                    "price_source_or_flag": priced["price_source_or_flag"],
                    "threshold_basis": priced["threshold_basis"],
                    "threshold_mean": priced["threshold_mean"],
                    "threshold_drop": priced["threshold_drop"],
                    "model_prob": "",
                    "model_prob_source": "NO_EVIDENCE_NO_BOOK_AND_NO_VARIANCE",
                    "leg_model_prob": "",
                    "tax_adj_ev": "",
                    "ticket_stake_usd": REAL_STAKE,
                    "real_stake_usd": REAL_STAKE,
                    "paper_units": PAPER_UNITS,
                    "thesis_bucket": spec.bucket,
                    "ticket_thesis": ticket_thesis,
                    "tier": spec.bucket,
                    "t90_flag": flag,
                    "t90_dependencies": dependency if dependency != "none" else "none",
                    "same_game_stack": stack,
                    "review_note": review,
                    "packet_poisson_p": priced["packet_poisson_p"],
                }
            )
            if spec.market == "receptions_q4":
                row["model_prob_source"] = "PACKET_POISSON_Q4_REC_NOT_A_BOOK_PRICE"
            rows.append(row)
    _assert_card(rows)
    pending = _pending_rows(players, games, starters, means, excluded)
    return {
        "rows": rows,
        "pending": pending,
        "excluded_names": sorted(excluded),
    }


def _assert_card(rows: list[dict[str, str]]) -> None:
    if any(row["book_american_odds"] for row in rows):
        raise PaperCardError("a paper row has American odds")
    if any(row["mode"] != MODE or row["real_stake_usd"] != REAL_STAKE for row in rows):
        raise PaperCardError("a row is not PAPER_TEST at $0")
    parlays: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        if row["ledger_role"] == "parlay":
            parlays[row["ticket_id"]].append(row)
    if not 3 <= len(parlays) <= 5:
        raise PaperCardError(f"parlay count is {len(parlays)}")
    for ticket_id, group in parlays.items():
        if not 2 <= len(group) <= 4:
            raise PaperCardError(f"{ticket_id} has {len(group)} legs")
        games = [row["game_id"] for row in group if row["market"] == "first_td"]
        if len(games) != len(set(games)):
            raise PaperCardError(f"{ticket_id} pairs two first_td legs in one game")
    unique = {row["leg_id"] for row in rows}
    if not 12 <= len(unique) <= 18:
        raise PaperCardError(f"unique leg count is {len(unique)}")
    reuse: dict[str, int] = defaultdict(int)
    for row in rows:
        if row["ledger_role"] == "parlay":
            reuse[row["leg_id"]] += 1
    if any(count > 2 for count in reuse.values()):
        raise PaperCardError("a leg is on more than 2 parlay tickets")


def _pending_rows(
    players: list[dict[str, str]],
    games: list[dict[str, object]],
    starters: list[dict[str, str]],
    means: list[dict[str, str]],
    excluded: set[str],
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for name in HOLD_PASS_PLAYERS:
        if loose_name(name) in excluded:
            raise PaperCardError(f"hold QB {name} is also hard-excluded")
        person = _one(players, "player", name)
        game = _find_game(games, person["team"], person["opp"])
        starter = _one(starters, "starter", name)
        if starter.get("starter_injury_status", "").lower() != "questionable":
            raise PaperCardError(f"{name} is not tagged Questionable in the starter file")
        mean_row = _one(
            [row for row in means if row["stat"] == "pass_yds"],
            "player",
            name,
        )
        drop, note = _pass_drop(game)
        line = half_line_below(float(mean_row["yards_per_game"]), drop)
        for index, market in enumerate(("pass_yds", "pass_yds_q4", "interceptions"), start=1):
            row = _blank_row()
            priced = market == "pass_yds"
            row.update(
                {
                    "slate_id": SLATE_ID,
                    "ticket_id": "PENDING_T90_INACTIVES",
                    "leg_id": f"P-{loose_name(name).replace(' ', '-')}-{market}",
                    "leg_num": str(index),
                    "ledger_role": "pending_t90",
                    "mode": MODE,
                    "game_id": str(game["game_id"]),
                    "packet_game": str(game["packet_game"]),
                    "kick_et": str(game["kick_et"]),
                    "player": name,
                    "player_name": name,
                    "gsis_id": person["gsis_id"],
                    "team": normalize_team(person["team"]),
                    "opp": normalize_team(person["opp"]),
                    "position": "QB",
                    "market": market,
                    "side": "over" if market != "interceptions" else "under",
                    "line": format_line(line) if priced else "",
                    "target_line": format_line(line) if priced else "",
                    "book_american_odds": "",
                    "price_source_or_flag": PRICE_FLAG if priced else NO_RATE,
                    "threshold_basis": (
                        f"pbp_weeks_1_11_pass_ypg_stepdown_{format_line(drop)}"
                        if priced
                        else NO_RATE
                    ),
                    "threshold_mean": mean_row["yards_per_game"] if priced else "",
                    "threshold_drop": format_line(drop) if priced else "",
                    "model_prob": "",
                    "model_prob_source": "PENDING_NOT_A_LOCKED_LEG",
                    "ticket_stake_usd": REAL_STAKE,
                    "real_stake_usd": REAL_STAKE,
                    "paper_units": "0",
                    "thesis_bucket": "pending_t90",
                    "ticket_thesis": "pending_t90",
                    "tier": "pending_t90",
                    "t90_flag": "questionable_qb",
                    "t90_dependencies": (
                        f"{name} is Questionable. Do not lock {market} before T-90 inactives. "
                        + note
                    ),
                    "review_note": "Isolated from the locked pre-Sunday tickets.",
                }
            )
            rows.append(row)
    return rows


def _markdown(card: dict[str, object]) -> str:
    rows = list(card["rows"])  # type: ignore[arg-type]
    pending = list(card["pending"])  # type: ignore[arg-type]
    by_ticket: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        by_ticket[row["ticket_id"]].append(row)
    lines = [
        f"# Week 13 paper test {SLATE_DAY}",
        "",
        "Mode is PAPER_TEST. Real stake is $0.00. Paper tracking stake is 1.0u per ticket.",
        "No sportsbook was opened. No American odds were invented.",
        "The Odds API key is not set. The Gaussian copula was not run.",
        "No model route was called. TypeSafe and JEV were not called.",
        "",
        "Monday grade command:",
        "",
        "```bash",
        "python -m ceminiparlays.week13_paper grade \\",
        "  --ledger config/week13/paper_tickets_2026-12-06.csv \\",
        "  --pbp /path/to/pbp_with_week_13.parquet \\",
        "  --out runs/2026-12-06-wk13-sunday/paper_grade.json",
        "```",
        "",
        "The play-by-play file must contain Week 13 final games.",
        "The local cache on 2026-12-05 stops at Week 11. Do not grade with that file.",
        "Cash P&L stays $0. A win has no unit payout until a book price exists.",
        "",
        "## Locked parlay tickets",
        "",
    ]
    for ticket_id in sorted(key for key in by_ticket if key.startswith("PT13-")):
        group = sorted(by_ticket[ticket_id], key=lambda row: int(row["leg_num"]))
        thesis = group[0]["ticket_thesis"]
        lines.append(f"### {ticket_id} ({thesis}, {len(group)} legs, 1.0u, $0)")
        lines.append("")
        for row in group:
            lines.append(
                f"- {row['leg_id']} {row['player']} {row['market']} {row['side']} "
                f"{row['target_line']} [{row['price_source_or_flag']}] "
                f"bucket {row['thesis_bucket']}"
            )
            if row["t90_dependencies"] != "none":
                lines.append(f"  - T-90: {row['t90_dependencies']}")
            if row["same_game_stack"]:
                lines.append(f"  - Stack: {row['same_game_stack']}")
        lines.append("")
    lines.extend(
        [
            "## Extra graded legs",
            "",
            "These legs are not a one-leg bet card. Monday still scores them.",
            "",
        ]
    )
    for row in rows:
        if row["ledger_role"] != "candidate":
            continue
        lines.append(
            f"- {row['leg_id']} {row['player']} {row['market']} {row['side']} "
            f"{row['target_line']}. {row['review_note']}"
        )
    lines.extend(
        [
            "",
            "## Pending T-90 queue",
            "",
            "These quarterbacks are Questionable. Their pass legs are not on a locked ticket.",
            "pass_yds has a step-down target. pass_yds_q4 and interceptions have no player rate.",
            "",
        ]
    )
    for row in pending:
        line = row["target_line"] or "NO_PACKET_PLAYER_RATE"
        lines.append(f"- {row['player']} {row['market']} {row['side']} {line}")
    lines.extend(
        [
            "",
            "## Gates applied",
            "",
            "- Isiah Pacheco (DET) is Out and Reserve/Injured. He is off the card.",
            "- Dyami Brown (WAS) is Reserve/Injured. He is off the card.",
            "- FanDuel leaves Dyami Brown's injury cell blank. The 5:25 PM club roster wins.",
            "- RJ Harvey, Romeo Doubs, and Jalen McMillan were activated Saturday and stay Questionable.",
            "- RJ Harvey is not on rush_yds_q4 OVER. DEN is BENCH_BLOWOUT_RISK at -16.5.",
            "- James Cook III and Jonah Coleman are not on rush_yds_q4 OVER.",
            "- BLOCKED_RB2_HURRYUP_FADE backs are not on the card.",
            "- GB@NO and CAR@MIN are domes. No wind fade is applied.",
            "- DET@ATL and PHI@ARI roofs are NO_EVIDENCE. No blind wind fade is applied.",
            "- WSH@TEN, CIN@CLE, and JAX@CHI keep a weather review note.",
            "- No first_td pair is on one game. No QB and WR share a ticket.",
            "- Full-game pass and rush means use pbp weeks 1-11 only. Week 12 is absent.",
            "- Q4 rush lines use the Sunday packet Q4 yards per game, minus a 5-yard step.",
            "- receptions_q4 is OVER 0.5, the packet preferred market.",
            "- total_q3 lines are the packet estimates. They are not book totals.",
            "",
            "Files: config/week13/paper_tickets_2026-12-06.csv, .json, and .md.",
            "Pending file: config/week13/pending_t90_2026-12-06.csv.",
            "The real-money bankroll file is not updated.",
            "",
        ]
    )
    return "\n".join(lines)


def write_card(card: dict[str, object], out_dir: Path | None = None) -> list[Path]:
    """Write the ledger. Copy the same files into the slate folder."""

    target = out_dir or OUT_DIR
    target.mkdir(parents=True, exist_ok=True)
    stem = f"paper_tickets_{SLATE_DAY}"
    csv_path = target / f"{stem}.csv"
    json_path = target / f"{stem}.json"
    md_path = target / f"{stem}.md"
    pending_path = target / f"pending_t90_{SLATE_DAY}.csv"
    rows = list(card["rows"])  # type: ignore[arg-type]
    pending = list(card["pending"])  # type: ignore[arg-type]
    _write_csv(csv_path, rows)
    _write_csv(pending_path, pending)
    payload = {
        "slate_id": SLATE_ID,
        "mode": MODE,
        "real_stake_usd": 0.0,
        "paper_units_per_ticket": 1.0,
        "generated_at": datetime.now(ET).isoformat(timespec="seconds"),
        "price_note": (
            "No Odds API key. No live prop feed. No American odds. "
            "No Gaussian copula price."
        ),
        "monday_grade_command": (
            "python -m ceminiparlays.week13_paper grade "
            "--ledger config/week13/paper_tickets_2026-12-06.csv "
            "--pbp /path/to/pbp_with_week_13.parquet "
            "--out runs/2026-12-06-wk13-sunday/paper_grade.json"
        ),
        "legs": rows,
        "pending_t90_inactives": pending,
    }
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(_markdown(card), encoding="utf-8")
    prelock_path = target / f"prelock_{SLATE_DAY}.json"
    save_prelock_snapshot(
        prelock_path,
        [prelock_record_from_mapping(row, paper=True) for row in rows],
        paper=True,
    )
    written = [csv_path, json_path, md_path, pending_path, prelock_path]
    if out_dir is None:
        SLATE_DIR.mkdir(parents=True, exist_ok=True)
        copies: list[Path] = []
        for path in written:
            dest = SLATE_DIR / path.name
            shutil.copy2(path, dest)
            copies.append(dest)
        written.extend(copies)
    return written


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _settle(row: dict[str, str], plays: list[dict]) -> tuple[str, float | None]:
    if row["ticket_id"].startswith("PENDING"):
        return "ungraded", None
    try:
        line = float(row["line"])
    except (TypeError, ValueError):
        return "ungraded", None
    if not any(_same_game(play, row) for play in plays):
        return "ungraded", None
    quarter = QUARTER.get(row["market"])
    if quarter is not None and not any(
        _same_game(play, row) and _quarter(play) == quarter for play in plays
    ):
        return "ungraded", None
    try:
        actual = actual_stat(plays, row)
    except AliasRequiredError:
        raise
    if actual is None:
        if row["market"] == "total_q3":
            return "ungraded", None
        if _player_in_game(plays, row):
            actual = 0.0
        else:
            return "void", None
    return _result(row["side"], line, actual), actual


def _ticket_result(results: list[str]) -> str:
    if any(result == "loss" for result in results):
        return "loss"
    if any(result == "ungraded" for result in results):
        return "ungraded"
    live = [result for result in results if result not in {"push", "void"}]
    if not live:
        return "void" if any(result == "void" for result in results) else "push"
    if all(result == "win" for result in live):
        return "win"
    return "ungraded"


def grade_paper(rows: list[dict[str, str]], plays: list[dict]) -> dict[str, object]:
    """Score legs and parlay tickets. Cash stake and cash P&L stay at 0."""

    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        if row.get("mode") not in {"", MODE}:
            raise PaperCardError(f"refusing to grade mode {row.get('mode')}")
        grouped[row["ticket_id"]].append(row)
    leg_results: dict[str, dict[str, object]] = {}
    tickets: list[dict[str, object]] = []
    for ticket_id, group in grouped.items():
        ordered = sorted(group, key=lambda row: int(float(row.get("leg_num") or 1)))
        settled = [_settle(row, plays) for row in ordered]
        results = [item[0] for item in settled]
        for row, (result, actual) in zip(ordered, settled, strict=True):
            leg_results[row["leg_id"]] = {
                "leg_id": row["leg_id"],
                "player": row.get("player") or row.get("player_name"),
                "market": row["market"],
                "side": row["side"],
                "line": row.get("line") or row.get("target_line"),
                "thesis_bucket": row.get("thesis_bucket") or row.get("tier"),
                "ledger_role": row.get("ledger_role", ""),
                "result": result,
                "actual": actual,
            }
        if ticket_id.startswith("CAND-") or ticket_id.startswith("PENDING"):
            continue
        tickets.append(
            {
                "ticket_id": ticket_id,
                "ticket_thesis": ordered[0].get("ticket_thesis", ""),
                "result": _ticket_result(results),
                "legs": [
                    {"leg_id": row["leg_id"], "result": result, "actual": actual}
                    for row, (result, actual) in zip(ordered, settled, strict=True)
                ],
                "paper_units": 1.0,
                "unit_pnl": "UNPRICED_NO_BOOK_ODDS",
                "cash_stake_usd": 0.0,
                "cash_pnl_usd": 0.0,
            }
        )
    buckets: dict[str, dict[str, int]] = {}
    for item in leg_results.values():
        bucket = str(item["thesis_bucket"])
        stats = buckets.setdefault(
            bucket,
            {"win": 0, "loss": 0, "push": 0, "void": 0, "ungraded": 0},
        )
        result = str(item["result"])
        if result not in stats:
            stats[result] = 0
        stats[result] += 1
    bucket_rates = {}
    for bucket, stats in sorted(buckets.items()):
        decided = stats["win"] + stats["loss"]
        bucket_rates[bucket] = {
            **stats,
            "hit_rate": None if decided == 0 else stats["win"] / decided,
        }
    parlay_wins = sum(1 for ticket in tickets if ticket["result"] == "win")
    parlay_losses = sum(1 for ticket in tickets if ticket["result"] == "loss")
    decided_tickets = parlay_wins + parlay_losses
    return {
        "mode": MODE,
        "cash_stake_usd": 0.0,
        "cash_pnl_usd": 0.0,
        "legs": list(leg_results.values()),
        "buckets": bucket_rates,
        "parlay_tickets": tickets,
        "parlay_wins": parlay_wins,
        "parlay_losses": parlay_losses,
        "parlay_hit_rate": None if decided_tickets == 0 else parlay_wins / decided_tickets,
    }


def format_grade(report: dict[str, object]) -> str:
    """One block of text for the Monday grade run."""

    rate = report["parlay_hit_rate"]
    rate_text = "na" if rate is None else f"{float(rate):.3f}"
    lines = [
        "mode=PAPER_TEST",
        f"cash_stake_usd={float(report['cash_stake_usd']):.2f}",
        f"cash_pnl_usd={float(report['cash_pnl_usd']):.2f}",
        (
            f"parlay_wins={report['parlay_wins']} parlay_losses={report['parlay_losses']} "
            f"parlay_hit_rate={rate_text}"
        ),
    ]
    buckets = report["buckets"]
    assert isinstance(buckets, dict)
    for bucket, stats in buckets.items():
        hit = stats["hit_rate"]
        hit_text = "na" if hit is None else f"{float(hit):.3f}"
        lines.append(
            f"bucket {bucket} win={stats['win']} loss={stats['loss']} "
            f"push={stats['push']} void={stats['void']} ungraded={stats['ungraded']} "
            f"hit_rate={hit_text}"
        )
    return "\n".join(lines)


def _load_plays(path: Path) -> list[dict]:
    if path.suffix == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict) and "plays" in payload:
            return list(payload["plays"])
        if isinstance(payload, list):
            return payload
        raise PaperCardError("summary JSON needs a plays list")
    import pandas as pd

    frame = pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)
    return frame.to_dict("records")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ceminiparlays.week13_paper")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build")
    grade = sub.add_parser("grade")
    grade.add_argument("--ledger", type=Path, required=True)
    grade.add_argument("--pbp", type=Path, default=None)
    grade.add_argument("--summary", type=Path, default=None)
    grade.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.cmd == "build":
        written = write_card(build_card())
        for path in written:
            print(path)
        return 0
    if args.pbp is None and args.summary is None:
        print("grade needs --pbp or --summary. A sportsbook history is not read.")
        return 2
    if args.pbp is not None and args.summary is not None:
        print("pass --pbp or --summary, not both")
        return 2
    source = args.pbp if args.pbp is not None else args.summary
    report = grade_paper(read_rows(args.ledger), _load_plays(source))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(format_grade(report))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
