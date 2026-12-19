"""Local slate desk built from public ESPN and NWS payloads.

This module does not open a socket. ``slate_fetch`` performs the HTTP calls.
A missing spread, total, or player line stays blank. Nothing here invents a
price, and nothing here writes a prelock or submits a bet.
"""

from __future__ import annotations

import csv
import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ceminiparlays.environment import (
    FIXED_DOME_VENUES,
    RETRACTABLE_VENUES,
    EnvRow,
    Environment,
    resolve_roof_state,
    unknown_roof_warnings,
    write_environment,
)
from ceminiparlays.markets import is_banned_quarter_prop
from ceminiparlays.names import strip_trailing_suffix
from ceminiparlays.odds import decimal_to_american
from ceminiparlays.prelock import NO_EVIDENCE
from ceminiparlays.q4_checkdown import q4_rb_role_eligible
from ceminiparlays.resources import REPO_ROOT, read_config_text
from ceminiparlays.roster import normalize_team

ET = ZoneInfo("America/New_York")
#: 2026 Week 1 Sunday. Later Sundays are seven days apart.
WEEK1_SUNDAY = date(2026, 9, 13)
DAY_CUTOFF_HOUR = 19
ESPN_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
ESPN_INJURIES = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries"
#: The operator named this QB1. A hard injury token still blocks CONFIRMED.
OPERATOR_QB1 = {"HOU": "C.J. Stroud"}
_DETAILS_PRICE = re.compile(r"\s*\([^)]*\)\s*$")
_DETAILS_LINE = re.compile(r"^([A-Za-z]{2,4})\s+([+-]?\d+(?:\.\d+)?)$")
_PICKS = {"PK", "EVEN", "PICK", "PICKEM", "PICK'EM"}
_STATUS_MAP = {
    "out": "out",
    "doubtful": "doubtful",
    "injured reserve": "ir",
    "injured-reserve": "ir",
    "injuredreserve": "ir",
    "ir": "ir",
    "reserve/injured": "ir",
    "reserve-injured": "ir",
    "pup": "pup",
    "reserve/pup": "pup",
    "reserve-pup": "pup",
    "physically unable to perform": "pup",
    "physically-unable-to-perform": "pup",
    "nfi": "nfi",
    "reserve/nfi": "nfi",
    "reserve-nfi": "nfi",
    "non-football injury": "nfi",
    "non-football-injury": "nfi",
    "non football injury": "nfi",
    "suspended": "suspended",
    "inactive": "inactive",
    "practice-squad": "practice-squad",
    "practice squad": "practice-squad",
}
_SKILL_TOP = 8
_Q4_TOP = 5
_MIN_SAMPLE_GAMES = 4
#: Pass attempts in a game that count as starter-level volume. A relief
#: appearance of one or two attempts is not a game sample for a QB.
MIN_STARTER_PASS_ATTEMPTS = 10
# lat, lon, roof. Copied from CeminiDFS src/ceminidfs/data/stadiums.py
# (greerreNFL/stadiums style). A home team that is not in this table does
# not get a guessed coordinate.
_STADIUM_ROWS: tuple[tuple[str, float, float, str], ...] = (
    ("ARI", 33.5276, -112.2626, "retractable"),
    ("ATL", 33.7554, -84.4008, "retractable"),
    ("BAL", 39.2780, -76.6227, "open"),
    ("BUF", 42.7738, -78.7869, "open"),
    ("CAR", 35.2258, -80.8528, "open"),
    ("CHI", 41.8623, -87.6167, "open"),
    ("CIN", 39.0955, -84.5160, "open"),
    ("CLE", 41.5061, -81.6995, "open"),
    ("DAL", 32.7473, -97.0945, "retractable"),
    ("DEN", 39.7439, -105.0201, "open"),
    ("DET", 42.3400, -83.0456, "dome"),
    ("GB", 44.5013, -88.0622, "open"),
    ("HOU", 29.6847, -95.4107, "retractable"),
    ("IND", 39.7601, -86.1639, "retractable"),
    ("JAX", 30.3239, -81.6373, "open"),
    ("KC", 39.0489, -94.4839, "open"),
    ("LAC", 33.9535, -118.3392, "semi_open"),
    ("LAR", 33.9535, -118.3392, "semi_open"),
    ("LV", 36.0908, -115.1830, "dome"),
    ("MIA", 25.9580, -80.2389, "open"),
    ("MIN", 44.9738, -93.2581, "dome"),
    ("NE", 42.0909, -71.2643, "open"),
    ("NO", 29.9509, -90.0810, "dome"),
    ("NYG", 40.8135, -74.0745, "open"),
    ("NYJ", 40.8135, -74.0745, "open"),
    ("PHI", 39.9008, -75.1675, "open"),
    ("PIT", 40.4468, -80.0158, "open"),
    ("SEA", 47.5952, -122.3316, "open"),
    ("SF", 37.4030, -121.9700, "open"),
    ("TB", 27.9759, -82.5033, "open"),
    ("TEN", 36.1665, -86.7713, "open"),
    ("WAS", 38.9077, -76.8645, "open"),
)
STADIUMS: dict[str, tuple[float, float, str]] = {
    normalize_team(team): (lat, lon, roof) for team, lat, lon, roof in _STADIUM_ROWS
}
ODDS_FIELDS = [
    "team",
    "opp",
    "spread",
    "implied_total",
    "over_under",
    "provider",
    "details",
    "source_url",
    "retrieved_et",
    "label",
]
STARTER_FIELDS = [
    "slate_date",
    "week",
    "team",
    "opp",
    "kickoff_et",
    "event_id",
    "starter",
    "starter_injury_status",
    "status",
    "backups_hard_exclude",
    "flagged_inactive_or_q_exclude",
    "sources",
    "injuries_source",
]
SCRATCH_FIELDS = ["player", "team", "pos", "token", "source", "retrieved", "label"]
ROSTER_FIELDS = [
    "player",
    "team",
    "pos",
    "roster_status",
    "source",
    "retrieved",
    "injury_status",
]
QUESTIONABLE_FIELDS = ["player", "team", "pos", "status"]
WEATHER_FIELDS = [
    "game",
    "kick",
    "roof",
    "roof_state",
    "nws_temp_f",
    "nws_wind",
    "nws_gust_mph",
    "nws_pop",
    "nws_short",
    "source",
    "retrieved",
]


def nfl_week(slate: date) -> int:
    """NFL week whose Sunday contains ``slate``. Monday stays with that Sunday."""

    weekday = slate.weekday()
    if weekday == 0:
        sunday = slate - timedelta(days=1)
    elif weekday == 6:
        sunday = slate
    else:
        sunday = slate + timedelta(days=6 - weekday)
    days = (sunday - WEEK1_SUNDAY).days
    if days < 0 or days % 7 != 0:
        raise ValueError(f"slate date {slate.isoformat()} is outside the 2026 Sunday map")
    return days // 7 + 1


def week_directory(config_root: Path, slate: date) -> Path:
    return Path(config_root) / f"week{nfl_week(slate)}"


def scoreboard_url(slate: date) -> str:
    return f"{ESPN_SCOREBOARD}?dates={slate.strftime('%Y%m%d')}"


def depth_url(team_id: str) -> str:
    return (
        "https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/"
        f"{team_id}/depthcharts"
    )


def roster_url(team_id: str) -> str:
    return (
        "https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/"
        f"{team_id}/roster"
    )


def nws_points_url(lat: float, lon: float) -> str:
    return f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}"


def desk_is_present(directory: Path, slate: date) -> bool:
    """True when the three desk files the composer reads are already on disk."""

    day = slate.isoformat()
    needed = (
        directory / "environment.csv",
        directory / f"environment_odds_{day}.csv",
        directory / f"qb_starters_{day}.csv",
    )
    return all(path.is_file() for path in needed)


def cell_number(value: float | None) -> str:
    if value is None:
        return ""
    text = f"{float(value):.4f}".rstrip("0").rstrip(".")
    if text in {"", "-0"}:
        return "0"
    return text


def format_kickoff(moment: datetime) -> str:
    local = moment.astimezone(ET)
    clock = local.strftime("%I:%M %p").lstrip("0")
    return f"{clock} ET"


def implied_team_total(over_under: float | None, team_spread: float | None) -> float | None:
    """``(over_under - team_spread) / 2``. A missing input stays missing."""

    if over_under is None or team_spread is None:
        return None
    return (float(over_under) - float(team_spread)) / 2.0


def break_even_american(model_prob: float | None) -> str:
    """American price at which ``model_prob`` is fair. A bad probability is not a price."""

    if model_prob is None:
        return NO_EVIDENCE
    try:
        prob = float(model_prob)
    except (TypeError, ValueError):
        return NO_EVIDENCE
    if not 0.0 < prob < 1.0:
        return NO_EVIDENCE
    decimal = 1.0 / prob
    if decimal <= 1.0:
        return NO_EVIDENCE
    return f"{decimal_to_american(decimal):+d}"


def name_parts(value: str) -> tuple[str, str] | None:
    """``(first initial, last name)``. ``C.J. Stroud`` and ``C.Stroud`` share a key."""

    text = strip_trailing_suffix(value or "").replace("'", "").replace("’", "")
    bits = [bit for bit in re.split(r"[\s.]+", text) if bit]
    if len(bits) >= 3 and bits[-2].lower() == "st":
        last = f"st{bits[-1].lower()}"
        return bits[0][0].lower(), last
    if len(bits) < 2:
        return None
    return bits[0][0].lower(), bits[-1].lower()


def hard_token(status: str) -> str:
    """Map one ESPN status onto a scratch token. A soft status returns ``""``."""

    return _STATUS_MAP.get((status or "").strip().lower(), "")


@dataclass(frozen=True)
class RoofPlan:
    roof: str
    weather_exposed: bool
    roof_state: str
    fetch_nws: bool
    note: str


def roof_plan(home: str) -> RoofPlan:
    """Roof for the home team. Fixed domes do not call NWS. Retractable stays unknown."""

    code = normalize_team(home)
    game_id = f"X@{code}"
    stadium = STADIUMS.get(code)
    if stadium is None:
        state = resolve_roof_state(game_id=game_id, roof="", indoor=None, typed="")
        return RoofPlan("", True, state, False, "NO_EVIDENCE stadium coordinates")
    _lat, _lon, kind = stadium
    if code in FIXED_DOME_VENUES or kind == "dome":
        roof, exposed, fetch = "dome", False, False
        note = "fixed_dome; no NWS request"
    elif code in RETRACTABLE_VENUES or kind == "retractable":
        roof, exposed, fetch = "retractable", True, True
        note = ""
    elif kind == "semi_open":
        roof, exposed, fetch = "semi_open", False, False
        note = "semi_open; no NWS request"
    else:
        roof, exposed, fetch = "open", True, True
        note = ""
    state = resolve_roof_state(game_id=game_id, roof=roof, indoor=None, typed="")
    return RoofPlan(roof, exposed, state, fetch, note)


@dataclass(frozen=True)
class SlateGame:
    event_id: str
    game_id: str
    away: str
    home: str
    away_id: str
    home_id: str
    kickoff: datetime
    venue: str
    provider: str
    details: str
    over_under: float | None
    away_spread: float | None
    home_spread: float | None


@dataclass(frozen=True)
class Starter:
    slate_date: str
    week: int
    team: str
    opp: str
    kickoff_et: str
    event_id: str
    starter: str
    starter_injury_status: str
    status: str
    backups_hard_exclude: str
    flagged_inactive_or_q_exclude: str
    sources: str
    injuries_source: str


@dataclass(frozen=True)
class Scratch:
    player: str
    team: str
    pos: str
    token: str
    source: str
    retrieved: str
    label: str


@dataclass(frozen=True)
class RosterPerson:
    player: str
    team: str
    pos: str
    roster_status: str
    source: str
    retrieved: str
    injury_status: str = ""


@dataclass(frozen=True)
class InjuryNote:
    player: str
    team: str
    pos: str
    status: str
    token: str


@dataclass(frozen=True)
class WeatherNote:
    game: str
    kick: str
    roof: str
    roof_state: str
    temp_f: str
    wind: str
    gust: str
    pop: str
    short: str
    source: str
    retrieved: str


@dataclass(frozen=True)
class Desk:
    games: tuple[SlateGame, ...]
    excluded: tuple[str, ...]
    environment: Environment
    starters: tuple[Starter, ...]
    scratches: tuple[Scratch, ...]
    roster: tuple[RosterPerson, ...]
    weather: tuple[WeatherNote, ...]
    roof_warnings: tuple[str, ...]
    questionable: tuple[InjuryNote, ...] = ()


def _number(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value != value:
        return ""
    return str(value).strip()


def parse_details_spreads(
    details: str,
    away: str,
    home: str,
) -> tuple[float, float] | None:
    """Team spreads from the ``details`` text. The raw ``spread`` sign is ignored.

    The named team receives the signed number. The other team receives the
    opposite number. ``PK`` is zero for both. A text this parser cannot read
    returns ``None`` for both sides.
    """

    text = _DETAILS_PRICE.sub("", (details or "").strip())
    if not text:
        return None
    if text.upper() in _PICKS:
        return 0.0, 0.0
    match = _DETAILS_LINE.fullmatch(text)
    if match is None:
        return None
    team = normalize_team(match.group(1))
    raw = match.group(2)
    number = float(raw)
    if not raw.startswith(("+", "-")):
        number = -abs(number)
    away_code = normalize_team(away)
    home_code = normalize_team(home)
    if team == away_code:
        return number, -number
    if team == home_code:
        return -number, number
    return None


def _person_name(node: object) -> str:
    if not isinstance(node, dict):
        return ""
    direct = _text(node.get("displayName") or node.get("fullName"))
    if direct:
        return direct
    inner = node.get("athlete")
    if isinstance(inner, dict):
        return _text(inner.get("displayName") or inner.get("fullName"))
    return ""


def _position(node: object) -> str:
    if not isinstance(node, dict):
        return ""
    pos = node.get("position")
    if isinstance(pos, dict):
        return _text(pos.get("abbreviation") or pos.get("name")).upper()
    if isinstance(pos, str):
        return pos.strip().upper()
    athlete = node.get("athlete")
    if isinstance(athlete, dict):
        return _position(athlete)
    return ""


def qb_names(payload: dict) -> list[str]:
    """Quarterbacks in depth-chart order from the first formation that lists them."""

    charts = payload.get("depthchart") or payload.get("depthcharts") or []
    if isinstance(charts, dict):
        charts = charts.get("items") or []
    names: list[str] = []
    for chart in charts:
        if not isinstance(chart, dict):
            continue
        positions = chart.get("positions") or {}
        slot: object = None
        if isinstance(positions, dict):
            slot = positions.get("qb") or positions.get("QB")
        elif isinstance(positions, list):
            for pos in positions:
                if not isinstance(pos, dict):
                    continue
                abbr = _position(pos) or _text(pos.get("abbreviation")).upper()
                if abbr == "QB":
                    slot = pos
                    break
        if not isinstance(slot, dict):
            continue
        for athlete in slot.get("athletes") or []:
            name = _person_name(athlete)
            if name and name not in names:
                names.append(name)
        if names:
            return names
    return names


def _kickoff(event: dict, competition: dict) -> datetime | None:
    raw = _text(competition.get("date") or event.get("date"))
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ET)
    return parsed


def _in_window(kickoff: datetime, slate: date, cutoff_hour: int) -> bool:
    local = kickoff.astimezone(ET)
    if local.date() != slate:
        return False
    return (local.hour * 60 + local.minute) < cutoff_hour * 60


def parse_scoreboard(
    payload: dict,
    slate: date,
    *,
    cutoff_hour: int = DAY_CUTOFF_HOUR,
) -> tuple[list[SlateGame], list[str]]:
    """Daytime games before the cutoff, plus labels for same-day games that are later."""

    kept: list[SlateGame] = []
    excluded: list[str] = []
    source_day = slate.isoformat()
    for event in payload.get("events") or []:
        if not isinstance(event, dict):
            continue
        competitions = event.get("competitions") or []
        competition = competitions[0] if competitions and isinstance(competitions[0], dict) else {}
        kickoff = _kickoff(event, competition)
        sides: dict[str, dict] = {}
        for row in competition.get("competitors") or []:
            if isinstance(row, dict) and row.get("homeAway") in {"home", "away"}:
                team = row.get("team") if isinstance(row.get("team"), dict) else {}
                sides[str(row.get("homeAway"))] = team
        away_team = sides.get("away") or {}
        home_team = sides.get("home") or {}
        away = normalize_team(_text(away_team.get("abbreviation")))
        home = normalize_team(_text(home_team.get("abbreviation")))
        if kickoff is None or not away or not home:
            continue
        label = f"{away}@{home} {format_kickoff(kickoff)}"
        local = kickoff.astimezone(ET)
        if local.date() != slate:
            continue
        if not _in_window(kickoff, slate, cutoff_hour):
            excluded.append(label)
            continue
        odds_list = competition.get("odds") or []
        odds = odds_list[0] if odds_list and isinstance(odds_list[0], dict) else {}
        provider = ""
        provider_node = odds.get("provider")
        if isinstance(provider_node, dict):
            provider = _text(provider_node.get("name"))
        details = _text(odds.get("details"))
        spreads = parse_details_spreads(details, away, home)
        away_spread = None if spreads is None else spreads[0]
        home_spread = None if spreads is None else spreads[1]
        venue = competition.get("venue") if isinstance(competition.get("venue"), dict) else {}
        kept.append(
            SlateGame(
                event_id=_text(event.get("id")),
                game_id=f"{source_day}-{away}@{home}",
                away=away,
                home=home,
                away_id=_text(away_team.get("id")),
                home_id=_text(home_team.get("id")),
                kickoff=kickoff,
                venue=_text(venue.get("fullName")),
                provider=provider,
                details=details,
                over_under=_number(odds.get("overUnder")),
                away_spread=away_spread,
                home_spread=home_spread,
            )
        )
    kept.sort(key=lambda game: (game.kickoff, game.game_id))
    return kept, excluded


def _team_name_map() -> dict[str, str]:
    raw = json.loads(read_config_text("nfl_teams.json"))
    return {str(name): normalize_team(str(code)) for name, code in raw.items()}


def injury_notes(
    payload: dict,
    id_to_team: dict[str, str],
) -> list[InjuryNote]:
    """One note per listed injury. Only slate team ids, abbreviations, or club names match."""

    names = _team_name_map()
    notes: list[InjuryNote] = []
    for group in payload.get("injuries") or []:
        if not isinstance(group, dict):
            continue
        team = id_to_team.get(_text(group.get("id")))
        if not team:
            nested = group.get("team") if isinstance(group.get("team"), dict) else {}
            abbr = _text(group.get("abbreviation") or nested.get("abbreviation"))
            if abbr:
                team = normalize_team(abbr)
            else:
                team = names.get(_text(group.get("displayName") or nested.get("displayName")), "")
        if not team or team not in set(id_to_team.values()):
            continue
        for item in group.get("injuries") or []:
            if not isinstance(item, dict):
                continue
            status = _text(item.get("status"))
            athlete = item.get("athlete") if isinstance(item.get("athlete"), dict) else item
            player = _person_name(athlete)
            if not player or not status:
                continue
            notes.append(
                InjuryNote(
                    player=player,
                    team=team,
                    pos=_position(athlete),
                    status=status,
                    token=hard_token(status),
                )
            )
    return notes


def _nested_injury_status(node: dict) -> str:
    """First hard injury status on the athlete, else the first listed status.

    ESPN can mark the roster row day-to-day while ``injuries[].status`` says
    Injured Reserve. The nested status is the one that scratches the player.
    A comment field is not read, because day-to-day notes contain the word
    injured.
    """

    injuries = node.get("injuries")
    if not isinstance(injuries, list):
        return ""
    texts: list[str] = []
    for item in injuries:
        if not isinstance(item, dict):
            continue
        text = _text(item.get("status"))
        if text:
            texts.append(text)
    for text in texts:
        if hard_token(text):
            return text
    return texts[0] if texts else ""


def roster_people(payload: dict, team: str, source: str, retrieved: str) -> list[RosterPerson]:
    """Every athlete on the club roster payload, including the practice squad."""

    people: list[RosterPerson] = []
    groups = payload.get("athletes") or []
    if isinstance(groups, dict):
        groups = [groups]
    flat: list[object] = []
    for group in groups:
        if isinstance(group, dict) and isinstance(group.get("items"), list):
            flat.extend(group.get("items") or [])
        elif isinstance(group, dict):
            flat.append(group)
    for node in flat:
        if not isinstance(node, dict):
            continue
        name = _person_name(node)
        if not name:
            continue
        status = node.get("status") if isinstance(node.get("status"), dict) else {}
        kind = _text(status.get("type") or status.get("name") or status.get("abbreviation")).lower()
        people.append(
            RosterPerson(
                player=name,
                team=normalize_team(team),
                pos=_position(node),
                roster_status=kind,
                source=source,
                retrieved=retrieved,
                injury_status=_nested_injury_status(node),
            )
        )
    return people


def _match_notes(notes: list[InjuryNote], team: str, player: str) -> list[InjuryNote]:
    parts = name_parts(player)
    if parts is None:
        return []
    found: list[InjuryNote] = []
    for note in notes:
        if note.team != team:
            continue
        if name_parts(note.player) == parts:
            found.append(note)
    return found


def _hard_label(
    team: str,
    name: str,
    notes: list[InjuryNote],
    roster: list[RosterPerson],
) -> tuple[str, str]:
    """Return ``(token, display)``. An empty token means the player is not a hard out."""

    matched = _match_notes(notes, team, name)
    hard_notes = [note for note in matched if note.token]
    if hard_notes:
        return hard_notes[0].token, hard_notes[0].status
    for person in _match_roster(roster, team, name):
        injury = hard_token(person.injury_status)
        if injury:
            return injury, person.injury_status or injury
        roster_token = hard_token(person.roster_status)
        if roster_token:
            return roster_token, person.roster_status or roster_token
    if matched:
        return "", matched[0].status
    return "", "not listed"


def _starter_for_team(
    *,
    game: SlateGame,
    team: str,
    opp: str,
    team_id: str,
    chart: list[str],
    notes: list[InjuryNote],
    roster: list[RosterPerson],
    week: int,
    slate: date,
    retrieved: str,
) -> Starter:
    """Use the operator QB1, then the depth chart, and skip a hard-out QB.

    A hard out is Out, Doubtful, IR, PUP, NFI, or practice squad on the injury
    feed or on the roster row. The next healthy chart name becomes QB1. If every
    listed QB is a hard out, the first name stays and the status is NOT_CONFIRMED.
    """

    override = OPERATOR_QB1.get(team, "")
    ordered: list[str] = []
    if override:
        ordered.append(override)
    for name in chart:
        if name and name not in ordered:
            ordered.append(name)
    skipped: list[str] = []
    chosen = ""
    chosen_label = "not listed"
    for name in ordered:
        token, label = _hard_label(team, name, notes, roster)
        if token:
            skipped.append(f"{name} ({label})")
            continue
        chosen = name
        chosen_label = label
        break
    if chosen:
        starter_name = chosen
        status = "CONFIRMED"
        injury_status = chosen_label
    elif ordered:
        starter_name = ordered[0]
        status = "NOT_CONFIRMED"
        _token, injury_status = _hard_label(team, starter_name, notes, roster)
    else:
        starter_name = ""
        status = NO_EVIDENCE
        injury_status = "not listed"
    backups = [item for item in skipped if not item.startswith(f"{starter_name} (")]
    flagged: list[str] = []
    for name in ordered:
        if not name or name == starter_name:
            continue
        token, label = _hard_label(team, name, notes, roster)
        if token:
            continue
        if label.strip().lower() in {"questionable", "q"}:
            flagged.append(f"{name} ({label})")
    source = f"ESPN depth chart QB order ({depth_url(team_id)}, retrieved {retrieved})"
    if override and starter_name != override:
        source = (
            f"{source}; operator QB1 {override} is a hard exclude; "
            "the next healthy depth-chart QB is used"
        )
    elif override:
        source = f"{source}; operator QB1 override {override}"
    return Starter(
        slate_date=slate.isoformat(),
        week=week,
        team=team,
        opp=opp,
        kickoff_et=format_kickoff(game.kickoff),
        event_id=game.event_id,
        starter=starter_name,
        starter_injury_status=injury_status,
        status=status,
        backups_hard_exclude="; ".join(backups),
        flagged_inactive_or_q_exclude="; ".join(flagged),
        sources=source,
        injuries_source=f"{ESPN_INJURIES} (retrieved {retrieved})",
    )


def _match_roster(people: list[RosterPerson], team: str, player: str) -> list[RosterPerson]:
    parts = name_parts(player)
    if parts is None:
        return []
    return [
        person
        for person in people
        if person.team == team and name_parts(person.player) == parts
    ]


def _scratches(
    notes: list[InjuryNote],
    roster: list[RosterPerson],
    *,
    injury_source: str,
    retrieved: str,
) -> list[Scratch]:
    rows: dict[tuple[str, str], Scratch] = {}
    for note in notes:
        if not note.token:
            continue
        key = (note.team, name_parts(note.player) or ("", note.player.lower()))
        rows[key] = Scratch(
            player=note.player,
            team=note.team,
            pos=note.pos,
            token=note.token,
            source=injury_source,
            retrieved=retrieved,
            label="CLAIMED",
        )
    for person in roster:
        token = hard_token(person.injury_status) or hard_token(person.roster_status)
        if not token:
            continue
        key = (person.team, name_parts(person.player) or ("", person.player.lower()))
        if key in rows:
            continue
        rows[key] = Scratch(
            player=person.player,
            team=person.team,
            pos=person.pos,
            token=token,
            source=person.source,
            retrieved=retrieved,
            label="CLAIMED",
        )
    ordered = list(rows.values())
    ordered.sort(key=lambda row: (row.team, row.token, row.player))
    return ordered


def questionable_notes(
    notes: list[InjuryNote],
    roster: list[RosterPerson],
    scratches: list[Scratch],
) -> list[InjuryNote]:
    """Questionable players who are not already a hard scratch.

    These rows are a T-90 check. They are not excludes.
    """

    hard: set[tuple[str, tuple[str, str]]] = set()
    for row in scratches:
        parts = name_parts(row.player)
        if parts is not None:
            hard.add((row.team, parts))
    found: dict[tuple[str, tuple[str, str]], InjuryNote] = {}
    for note in notes:
        if note.token or note.status.strip().lower() not in {"questionable", "q"}:
            continue
        parts = name_parts(note.player)
        if parts is None or (note.team, parts) in hard:
            continue
        found[(note.team, parts)] = note
    for person in roster:
        if hard_token(person.injury_status) or hard_token(person.roster_status):
            continue
        if person.injury_status.strip().lower() not in {"questionable", "q"}:
            continue
        parts = name_parts(person.player)
        if parts is None or (person.team, parts) in hard or (person.team, parts) in found:
            continue
        found[(person.team, parts)] = InjuryNote(
            player=person.player,
            team=person.team,
            pos=person.pos,
            status=person.injury_status,
            token="",
        )
    rows = list(found.values())
    rows.sort(key=lambda row: (row.team, row.player))
    return rows


def kickoff_period(payload: dict | None, kickoff: datetime) -> dict | None:
    """The NWS hour that contains the kickoff. A forecast that stops early is not used."""

    if not payload:
        return None
    periods = (payload.get("properties") or {}).get("periods") or []
    target = kickoff.astimezone(ET)
    for period in periods:
        if not isinstance(period, dict):
            continue
        try:
            start = datetime.fromisoformat(_text(period.get("startTime")))
            end = datetime.fromisoformat(_text(period.get("endTime")))
        except ValueError:
            continue
        if start.tzinfo is None:
            start = start.replace(tzinfo=ET)
        if end.tzinfo is None:
            end = end.replace(tzinfo=ET)
        if start <= target < end:
            return period
    return None


def _wind_mph(text: str) -> float | None:
    numbers = re.findall(r"\d+(?:\.\d+)?", text or "")
    if not numbers:
        return None
    return float(numbers[-1])


def period_weather(period: dict | None) -> tuple[str, str, str, str, str]:
    """Temp, wind text, gust, POP, and the short forecast. Missing fields stay blank."""

    if not period:
        return ("", "", "", "", "")
    temp = cell_number(_number(period.get("temperature")))
    wind = _text(period.get("windSpeed"))
    direction = _text(period.get("windDirection"))
    wind_text = f"{wind} {direction}".strip()
    gust = cell_number(_wind_mph(_text(period.get("windGust"))))
    pop_node = period.get("probabilityOfPrecipitation")
    pop_value = None
    if isinstance(pop_node, dict):
        pop_value = _number(pop_node.get("value"))
    return (temp, wind_text, gust, cell_number(pop_value), _text(period.get("shortForecast")))


def build_desk(
    *,
    slate: date,
    scoreboard: dict,
    depth_by_team_id: dict[str, dict],
    roster_by_team_id: dict[str, dict],
    injuries: dict,
    hourly_by_home: dict[str, dict | None],
    nws_source_by_home: dict[str, str],
    retrieved: str,
    cutoff_hour: int = DAY_CUTOFF_HOUR,
) -> Desk:
    """Build the desk tables from payloads that are already on this machine."""

    games, excluded = parse_scoreboard(scoreboard, slate, cutoff_hour=cutoff_hour)
    if not games:
        raise ValueError(f"scoreboard has no daytime games for {slate.isoformat()}")
    week = nfl_week(slate)
    id_to_team: dict[str, str] = {}
    for game in games:
        if game.away_id:
            id_to_team[game.away_id] = game.away
        if game.home_id:
            id_to_team[game.home_id] = game.home
    notes = injury_notes(injuries, id_to_team)
    roster: list[RosterPerson] = []
    for team_id, team in sorted(id_to_team.items(), key=lambda item: item[1]):
        payload = roster_by_team_id.get(team_id) or {}
        roster.extend(roster_people(payload, team, roster_url(team_id), retrieved))
    scratches = _scratches(notes, roster, injury_source=ESPN_INJURIES, retrieved=retrieved)
    questionable = questionable_notes(notes, roster, scratches)
    starters: list[Starter] = []
    for game in games:
        for team, opp, team_id in (
            (game.away, game.home, game.away_id),
            (game.home, game.away, game.home_id),
        ):
            chart = qb_names(depth_by_team_id.get(team_id) or {})
            starters.append(
                _starter_for_team(
                    game=game,
                    team=team,
                    opp=opp,
                    team_id=team_id,
                    chart=chart,
                    notes=notes,
                    roster=roster,
                    week=week,
                    slate=slate,
                    retrieved=retrieved,
                )
            )
    environment: Environment = {}
    weather_rows: list[WeatherNote] = []
    for game in games:
        plan = roof_plan(game.home)
        period = kickoff_period(hourly_by_home.get(game.home), game.kickoff) if plan.fetch_nws else None
        temp, wind_text, gust, pop_text, short = period_weather(period)
        wind = _wind_mph(wind_text) if plan.fetch_nws and period else None
        pop = _number(pop_text) if plan.fetch_nws and period else None
        if not plan.fetch_nws:
            source = plan.note
            temp = gust = pop_text = "skip"
            wind_text = short = "skip"
        elif period is None:
            source = nws_source_by_home.get(game.home) or NO_EVIDENCE
            temp = wind_text = gust = pop_text = short = NO_EVIDENCE
        else:
            source = nws_source_by_home.get(game.home) or "api.weather.gov hourly"
        for team, opp, spread in (
            (game.away, game.home, game.away_spread),
            (game.home, game.away, game.home_spread),
        ):
            environment[(team, opp)] = EnvRow(
                game_id=game.game_id,
                team=team,
                opponent=opp,
                implied_total=implied_team_total(game.over_under, spread),
                spread=spread,
                roof=plan.roof,
                weather_exposed=plan.weather_exposed,
                wind_mph=wind,
                precip_pop=pop,
                roof_state=plan.roof_state,
            )
        weather_rows.append(
            WeatherNote(
                game=f"{game.away}@{game.home}",
                kick=format_kickoff(game.kickoff),
                roof=plan.roof,
                roof_state=plan.roof_state,
                temp_f=temp,
                wind=wind_text,
                gust=gust,
                pop=pop_text,
                short=short,
                source=source,
                retrieved=retrieved,
            )
        )
    warnings = tuple(unknown_roof_warnings(environment))
    return Desk(
        games=tuple(games),
        excluded=tuple(excluded),
        environment=environment,
        starters=tuple(starters),
        scratches=tuple(scratches),
        roster=tuple(roster),
        weather=tuple(weather_rows),
        roof_warnings=warnings,
        questionable=tuple(questionable),
    )


def _write_rows(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_desk(directory: Path, desk: Desk, *, source_url: str, retrieved: str) -> None:
    """Write the desk CSVs. This does not write a card or a prelock file."""

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    write_environment(directory / "environment.csv", desk.environment)
    odds: list[dict[str, str]] = []
    for game in desk.games:
        for team, opp, spread in (
            (game.away, game.home, game.away_spread),
            (game.home, game.away, game.home_spread),
        ):
            implied = implied_team_total(game.over_under, spread)
            complete = spread is not None and implied is not None and game.over_under is not None
            odds.append(
                {
                    "team": team,
                    "opp": opp,
                    "spread": cell_number(spread),
                    "implied_total": cell_number(implied),
                    "over_under": cell_number(game.over_under),
                    "provider": game.provider,
                    "details": game.details,
                    "source_url": source_url,
                    "retrieved_et": retrieved,
                    "label": "CLAIMED" if complete else NO_EVIDENCE,
                }
            )
    day = desk.starters[0].slate_date if desk.starters else "slate"
    _write_rows(directory / f"environment_odds_{day}.csv", ODDS_FIELDS, odds)
    _write_rows(
        directory / f"qb_starters_{day}.csv",
        STARTER_FIELDS,
        [starter.__dict__ for starter in desk.starters],
    )
    _write_rows(
        directory / f"scratches_{day}.csv",
        SCRATCH_FIELDS,
        [row.__dict__ for row in desk.scratches],
    )
    _write_rows(
        directory / f"roster_{day}.csv",
        ROSTER_FIELDS,
        [row.__dict__ for row in desk.roster],
    )
    _write_rows(
        directory / f"questionable_{day}.csv",
        QUESTIONABLE_FIELDS,
        [
            {
                "player": row.player,
                "team": row.team,
                "pos": row.pos,
                "status": row.status,
            }
            for row in desk.questionable
        ],
    )
    _write_rows(
        directory / f"weather_{day}.csv",
        WEATHER_FIELDS,
        [
            {
                "game": row.game,
                "kick": row.kick,
                "roof": row.roof,
                "roof_state": row.roof_state,
                "nws_temp_f": row.temp_f,
                "nws_wind": row.wind,
                "nws_gust_mph": row.gust,
                "nws_pop": row.pop,
                "nws_short": row.short,
                "source": row.source,
                "retrieved": row.retrieved,
            }
            for row in desk.weather
        ],
    )


def _read_dicts(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


@dataclass(frozen=True)
class Rate:
    team: str
    name: str
    stat: str
    per_game: float
    games: int
    samples: tuple[float, ...] = ()


@dataclass(frozen=True)
class MeanBook:
    source: str
    rates: tuple[Rate, ...]
    last_touches: dict[tuple[str, str, str], float]


def _flag(value: object) -> bool:
    number = _number(value)
    return number is not None and number > 0


def means_from_plays(plays: list[dict[str, object]], *, before_week: int) -> MeanBook:
    """Per-game means from play rows. Weeks at or after ``before_week`` are left out.

    The last-game touch count is rushes plus receptions in that player's latest
    week. Two raw names that share a team, initial, and last name stay one key.
    """

    yards: dict[tuple[str, str, str, str, int], float] = {}
    names: dict[tuple[str, str, str], str] = {}
    touches: dict[tuple[str, str, str, int], float] = {}
    attempts: dict[tuple[str, str, str, int], float] = {}
    for play in plays:
        week_number = _number(play.get("week"))
        if week_number is None or int(week_number) >= before_week or int(week_number) < 1:
            continue
        week = int(week_number)
        team = normalize_team(_text(play.get("team") or play.get("posteam")))
        if not team:
            continue
        qtr = _number(play.get("qtr"))
        quarter = int(qtr) if qtr is not None else 0

        def add(stat: str, person: str, amount: float) -> None:
            parts = name_parts(person)
            if parts is None:
                return
            key = (team, parts[0], parts[1])
            current = names.get(key, "")
            if len(person) > len(current):
                names[key] = person
            slot = (*key, stat, week)
            yards[slot] = yards.get(slot, 0.0) + amount

        passer = _text(play.get("passer"))
        rusher = _text(play.get("rusher"))
        receiver = _text(play.get("receiver"))
        if _flag(play.get("pass_attempt")) and passer:
            add("pass_yds", passer, _number(play.get("passing_yards")) or 0.0)
            parts = name_parts(passer)
            if parts is not None:
                attempt_key = (team, parts[0], parts[1], week)
                attempts[attempt_key] = attempts.get(attempt_key, 0.0) + 1.0
        if _flag(play.get("rush_attempt")) and rusher:
            gained = _number(play.get("rushing_yards")) or 0.0
            add("rush_yds", rusher, gained)
            if quarter == 4:
                add("rush_yds_q4", rusher, gained)
            parts = name_parts(rusher)
            if parts is not None:
                touch_key = (team, parts[0], parts[1], week)
                touches[touch_key] = touches.get(touch_key, 0.0) + 1.0
        if _flag(play.get("pass_attempt")) and receiver:
            complete = _flag(play.get("complete_pass"))
            if complete:
                gained = _number(play.get("receiving_yards")) or 0.0
            else:
                gained = 0.0
            add("rec_yds", receiver, gained)
            add("receptions", receiver, 1.0 if complete else 0.0)
            if quarter == 4:
                add("rec_yds_q4", receiver, gained)
                if complete:
                    add("receptions_q4", receiver, 1.0)
            if complete:
                parts = name_parts(receiver)
                if parts is not None:
                    touch_key = (team, parts[0], parts[1], week)
                    touches[touch_key] = touches.get(touch_key, 0.0) + 1.0
    totals: dict[tuple[str, str, str, str], list[float]] = {}
    for (team, initial, last, stat, _week), amount in yards.items():
        if stat == "pass_yds":
            if attempts.get((team, initial, last, _week), 0.0) < MIN_STARTER_PASS_ATTEMPTS:
                # A one-attempt relief game is not a starter sample. Keeping it
                # drags the median to a few yards and saturates every under.
                continue
        totals.setdefault((team, initial, last, stat), []).append(amount)
    rates: list[Rate] = []
    for (team, initial, last, stat), samples in sorted(totals.items()):
        rates.append(
            Rate(
                team=team,
                name=names.get((team, initial, last), ""),
                stat=stat,
                per_game=sum(samples) / len(samples),
                games=len(samples),
                samples=tuple(samples),
            )
        )
    last: dict[tuple[str, str, str], float] = {}
    weeks_for: dict[tuple[str, str, str], int] = {}
    for (team, initial, last_name, week), count in touches.items():
        key = (team, initial, last_name)
        if week >= weeks_for.get(key, -1):
            weeks_for[key] = week
            last[key] = count
    return MeanBook(source="", rates=tuple(rates), last_touches=last)


def find_pbp(explicit: Path | None = None) -> Path | None:
    """Local play-by-play file. A missing file is ``None``. This does not download."""

    if explicit is not None:
        path = Path(explicit)
        return path if path.is_file() else None
    env = os.environ.get("CEMINI_PBP", "").strip()
    if env and Path(env).is_file():
        return Path(env)
    sibling = REPO_ROOT.parent / "CeminiDFS" / "artifacts" / "cache" / "pbp_2026.parquet"
    if sibling.is_file():
        return sibling
    return None


def load_mean_book(path: Path, *, before_week: int, slate: date) -> MeanBook:
    """Read a local parquet. Import pandas only when this function runs."""

    import pandas as pd

    columns = [
        "week",
        "season_type",
        "game_date",
        "posteam",
        "qtr",
        "passer",
        "passer_player_name",
        "rusher",
        "rusher_player_name",
        "receiver",
        "receiver_player_name",
        "pass_attempt",
        "rush_attempt",
        "complete_pass",
        "passing_yards",
        "rushing_yards",
        "receiving_yards",
    ]
    frame = pd.read_parquet(path, columns=columns)
    kind = frame["season_type"].fillna("").astype(str)
    frame = frame[kind.eq("REG")]
    frame = frame[frame["week"].fillna(0).astype(int) < before_week]
    frame = frame[frame["game_date"].fillna("").astype(str) < slate.isoformat()]
    if frame.empty:
        return MeanBook(
            source=f"{path} has no regular-season plays before {slate.isoformat()}",
            rates=(),
            last_touches={},
        )
    weeks = sorted(int(item) for item in frame["week"].dropna().unique())
    last_date = str(frame["game_date"].max())
    plays: list[dict[str, object]] = []
    for row in frame.itertuples(index=False):
        passer = _text(row.passer) or _text(row.passer_player_name)
        rusher = _text(row.rusher) or _text(row.rusher_player_name)
        receiver = _text(row.receiver) or _text(row.receiver_player_name)
        plays.append(
            {
                "week": row.week,
                "team": row.posteam,
                "qtr": row.qtr,
                "passer": passer,
                "rusher": rusher,
                "receiver": receiver,
                "pass_attempt": row.pass_attempt,
                "rush_attempt": row.rush_attempt,
                "complete_pass": row.complete_pass,
                "passing_yards": row.passing_yards,
                "rushing_yards": row.rushing_yards,
                "receiving_yards": row.receiving_yards,
            }
        )
    book = means_from_plays(plays, before_week=before_week)
    week_text = f"{weeks[0]}-{weeks[-1]}" if weeks else "none"
    source = (
        f"{path} weeks {week_text} through {last_date}. "
        "Plays on or after the slate date are not in the mean. Not a book line."
    )
    return MeanBook(source=source, rates=book.rates, last_touches=book.last_touches)


_MODELED_STATS = frozenset(
    {
        "pass_yds",
        "rush_yds",
        "rec_yds",
        "receptions",
    }
)
_Q4_DIST_STATS = frozenset({"receptions_q4", "rec_yds_q4", "rush_yds_q4"})


def distribution_rows(
    book: MeanBook,
    roster: list[RosterPerson],
) -> list[dict[str, str]]:
    """Median and sample SD rows the fair model can price.

    A row needs at least four game samples and a positive median. The player
    key is ``fold_name`` of the one matching roster name, so it joins a Hard
    Rock line. Quarter rows are roster RBs who clear the touch floor. Touchdown
    markets are not built here. A scoring-only sample would inflate the rate.
    """

    import statistics

    from ceminiparlays.fair import choose_family
    from ceminiparlays.names import fold_name

    index: dict[tuple[str, str, str], list[RosterPerson]] = {}
    for person in roster:
        key = _person_key(person.team, person.player)
        if key is None:
            continue
        if hard_token(person.roster_status) or hard_token(person.injury_status):
            continue
        index.setdefault(key, []).append(person)
    rows: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for rate in book.rates:
        if rate.stat not in _MODELED_STATS or rate.games < _MIN_SAMPLE_GAMES:
            continue
        if is_banned_quarter_prop(rate.stat):
            continue
        if len(rate.samples) < _MIN_SAMPLE_GAMES:
            continue
        parts = name_parts(rate.name)
        if parts is None:
            continue
        key = (normalize_team(rate.team), parts[0], parts[1])
        people = index.get(key, [])
        if len(people) != 1:
            continue
        person = people[0]
        if rate.stat in _Q4_DIST_STATS:
            if person.pos != "RB":
                continue
            if not q4_rb_role_eligible(
                bucket="q4_checkdown",
                snap_share=None,
                offensive_touches=book.last_touches.get(key),
            ):
                continue
        median = float(statistics.median(rate.samples))
        if median <= 0:
            continue
        sigma = float(statistics.pstdev(rate.samples)) if len(rate.samples) > 1 else 0.0
        player_key = fold_name(person.player)
        ident = (player_key, rate.stat)
        if ident in seen:
            continue
        seen.add(ident)
        rows.append(
            {
                "player_name": person.player,
                "player_key": player_key,
                "stat_type": rate.stat,
                "median": f"{median:.6f}",
                "sigma": f"{sigma:.6f}",
                "family": choose_family(rate.stat, median),
                "games": str(len(rate.samples)),
            }
        )
    rows.sort(key=lambda row: (row["stat_type"], row["player_key"]))
    return rows


def write_distributions(path: Path, book: MeanBook, roster: list[RosterPerson]) -> int:
    """Write the distribution CSV. Returns the row count."""

    rows = distribution_rows(book, roster)
    fields = ["player_name", "player_key", "stat_type", "median", "sigma", "family", "games"]
    _write_rows(path, fields, rows)
    return len(rows)


def _proj_text(stat: str, value: float) -> str:
    if stat == "receptions_q4":
        return f"{value:.2f}"
    return f"{value:.1f}"


def _index_rates(book: MeanBook) -> dict[tuple[str, str, str, str], list[Rate]]:
    index: dict[tuple[str, str, str, str], list[Rate]] = {}
    for rate in book.rates:
        parts = name_parts(rate.name)
        if parts is None:
            continue
        index.setdefault((rate.team, parts[0], parts[1], rate.stat), []).append(rate)
    return index


def _exclude_keys(names: list[str]) -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    for name in names:
        parts = name_parts(name)
        if parts is not None:
            keys.add(parts)
    return keys


def _person_key(team: str, player: str) -> tuple[str, str, str] | None:
    parts = name_parts(player)
    if parts is None:
        return None
    return (normalize_team(team), parts[0], parts[1])


@dataclass(frozen=True)
class ScreenLeg:
    player_game: str
    market: str
    side: str
    model_proj: str
    model_prob: str
    break_even_odds: str
    kickoff_window: str


def _blocked(team: str, player: str, scratches: list[Scratch], excludes: set[tuple[str, str]]) -> bool:
    parts = name_parts(player)
    if parts is None:
        return False
    if parts in excludes:
        return True
    for row in scratches:
        if row.team == normalize_team(team) and name_parts(row.player) == parts and row.token:
            return True
    return False


def screen_legs(
    *,
    starters: list[Starter],
    scratches: list[Scratch],
    roster: list[RosterPerson],
    means: MeanBook | None,
    excludes: list[str],
) -> tuple[dict[str, list[ScreenLeg]], list[str]]:
    """Candidate rows. ``model_prob`` stays ``NO_EVIDENCE`` until a line is posted.

    Quarter markets stay empty. The coin-flip quarter ban is permanent.
    This function does not compose a ticket.
    """

    notes: list[str] = []
    exclude_keys = _exclude_keys(excludes)
    rates = _index_rates(means) if means is not None else {}
    sections: dict[str, list[ScreenLeg]] = {
        "pass_yds": [],
        "rush_yds": [],
        "rec_yds": [],
        "receptions_q4": [],
        "rec_yds_q4": [],
    }
    for starter in starters:
        if starter.status != "CONFIRMED":
            continue
        if _blocked(starter.team, starter.starter, scratches, exclude_keys):
            continue
        proj = NO_EVIDENCE
        key = _person_key(starter.team, starter.starter)
        if key is not None:
            hits = rates.get((*key, "pass_yds"), [])
            if len(hits) == 1:
                proj = _proj_text("pass_yds", hits[0].per_game)
        sections["pass_yds"].append(
            ScreenLeg(
                player_game=f"{starter.starter} {starter.team}@{starter.opp}",
                market="pass_yds",
                side=NO_EVIDENCE,
                model_proj=proj,
                model_prob=NO_EVIDENCE,
                break_even_odds=NO_EVIDENCE,
                kickoff_window=starter.kickoff_et,
            )
        )
    if means is None:
        notes.append("skill markets=NO_EVIDENCE (no local play-by-play file)")
        notes.append("q4_rb_markets=excluded (snap share and touches are both missing)")
        return sections, notes
    roster_index: dict[tuple[str, str, str], list[RosterPerson]] = {}
    for person in roster:
        key = _person_key(person.team, person.player)
        if key is None or hard_token(person.roster_status) or hard_token(person.injury_status):
            continue
        roster_index.setdefault(key, []).append(person)
    opp_of = {row.team: (row.opp, row.kickoff_et) for row in starters}

    def skill_rows(stat: str, limit: int, rb_only: bool) -> list[ScreenLeg]:
        pool: list[tuple[float, ScreenLeg]] = []
        seen: set[tuple[str, str, str]] = set()
        for rate in means.rates:
            if rate.stat != stat or rate.games < _MIN_SAMPLE_GAMES:
                continue
            parts = name_parts(rate.name)
            if parts is None:
                continue
            key = (rate.team, parts[0], parts[1])
            if key in seen or _blocked(rate.team, rate.name, scratches, exclude_keys):
                continue
            people = roster_index.get(key, [])
            if len(people) != 1:
                continue
            person = people[0]
            if rb_only:
                if person.pos != "RB":
                    continue
                touches = means.last_touches.get(key)
                if not q4_rb_role_eligible(
                    bucket="q4_checkdown",
                    snap_share=None,
                    offensive_touches=touches,
                ):
                    continue
            game = opp_of.get(rate.team)
            if game is None:
                continue
            seen.add(key)
            pool.append(
                (
                    rate.per_game,
                    ScreenLeg(
                        player_game=f"{person.player} {rate.team}@{game[0]}",
                        market=stat,
                        side=NO_EVIDENCE,
                        model_proj=_proj_text(stat, rate.per_game),
                        model_prob=NO_EVIDENCE,
                        break_even_odds=NO_EVIDENCE,
                        kickoff_window=game[1],
                    ),
                )
            )
        pool.sort(key=lambda item: (-item[0], item[1].player_game))
        return [leg for _value, leg in pool[:limit]]

    sections["rush_yds"] = skill_rows("rush_yds", _SKILL_TOP, False)
    sections["rec_yds"] = skill_rows("rec_yds", _SKILL_TOP, False)
    sections["receptions_q4"] = []
    sections["rec_yds_q4"] = []
    notes.append("q4_rb_markets=banned")
    return sections, notes


def _table(legs: list[ScreenLeg]) -> list[str]:
    header = (
        "| player/game | market | side | model_proj | model_prob | break_even_odds | kickoff_window |"
    )
    rule = "| --- | --- | --- | --- | --- | --- | --- |"
    lines = [header, rule]
    if not legs:
        lines.append(f"| {NO_EVIDENCE} |  |  |  |  |  |  |")
        return lines
    for leg in legs:
        lines.append(
            "| "
            + " | ".join(
                [
                    leg.player_game,
                    leg.market,
                    leg.side,
                    leg.model_proj,
                    leg.model_prob,
                    leg.break_even_odds,
                    leg.kickoff_window,
                ]
            )
            + " |"
        )
    return lines


def render_step_a(
    directory: Path,
    slate: date,
    *,
    excludes: list[str],
    exclude_note: str,
    live_strict: bool,
    max_tickets_per_leg: int,
    budget: str,
    pbp: Path | None,
) -> str:
    """Printable Step A text. This function does not compose and does not write a prelock."""

    directory = Path(directory)
    day = slate.isoformat()
    starters_path = directory / f"qb_starters_{day}.csv"
    scratch_path = directory / f"scratches_{day}.csv"
    roster_path = directory / f"roster_{day}.csv"
    env_path = directory / "environment.csv"
    for path in (env_path, starters_path, scratch_path):
        if not path.is_file():
            raise FileNotFoundError(f"slate input missing: {path}")
    from ceminiparlays.environment import read_environment

    environment = read_environment(env_path)
    warnings = unknown_roof_warnings(environment)
    starter_rows = [
        Starter(
            slate_date=row["slate_date"],
            week=int(row["week"]),
            team=row["team"],
            opp=row["opp"],
            kickoff_et=row["kickoff_et"],
            event_id=row["event_id"],
            starter=row["starter"],
            starter_injury_status=row["starter_injury_status"],
            status=row["status"],
            backups_hard_exclude=row["backups_hard_exclude"],
            flagged_inactive_or_q_exclude=row["flagged_inactive_or_q_exclude"],
            sources=row["sources"],
            injuries_source=row["injuries_source"],
        )
        for row in _read_dicts(starters_path)
    ]
    scratch_rows = [
        Scratch(
            player=row["player"],
            team=row["team"],
            pos=row.get("pos", ""),
            token=row["token"],
            source=row.get("source", ""),
            retrieved=row.get("retrieved", ""),
            label=row.get("label", ""),
        )
        for row in _read_dicts(scratch_path)
        if hard_token(row.get("token", ""))
    ]
    roster_rows: list[RosterPerson] = []
    if roster_path.is_file():
        roster_rows = [
            RosterPerson(
                player=row["player"],
                team=row["team"],
                pos=row.get("pos", ""),
                roster_status=row.get("roster_status", ""),
                source=row.get("source", ""),
                retrieved=row.get("retrieved", ""),
                injury_status=row.get("injury_status", ""),
            )
            for row in _read_dicts(roster_path)
        ]
    means: MeanBook | None = None
    if pbp is not None and pbp.is_file():
        means = load_mean_book(pbp, before_week=nfl_week(slate), slate=slate)
    sections, notes = screen_legs(
        starters=starter_rows,
        scratches=scratch_rows,
        roster=roster_rows,
        means=means,
        excludes=excludes,
    )
    hou = next((row for row in starter_rows if row.team == "HOU"), None)
    hou_line = "HOU QB1=NO_EVIDENCE"
    if hou is not None:
        hou_line = f"HOU QB1={hou.starter or NO_EVIDENCE} status={hou.status}"
    lines = [
        "STOP. No live ticket was composed. "
        f"prelock_{day}.json was not written.",
        "Paste Hard Rock displayed lines and American odds before a live compose.",
        (
            f"guards: max_tickets_per_leg={max_tickets_per_leg}; "
            "q4_rb_floor=snap_share>=0.15 OR touches>=2.0; missing both excludes"
        ),
        f"live_strict={'on' if live_strict else 'off'}",
        f"budget_usd={budget} (not applied)",
        "ev_rank=NO_EVIDENCE",
        "slip_size=not chosen",
        "copula=not run",
        "side=NO_EVIDENCE until a displayed line is pasted",
        "model_prob=NO_EVIDENCE (no player line, so break_even_odds is not a price)",
        hou_line,
        f"roof_unknown={len(warnings)}",
    ]
    lines.extend(warnings)
    if excludes:
        joined = "; ".join(excludes)
        lines.append(f"dry_run_exclude={joined}")
        lines.append(f"dry_run_note={exclude_note}")
    if means is None:
        lines.append("model_proj_source=NO_EVIDENCE")
    else:
        lines.append(f"model_proj_source={means.source}")
        lines.append(
            "rank_basis=yards_per_game within each market. This is not model EV."
        )
    lines.extend(notes)
    lines.append("total_q3=NO_EVIDENCE (no posted quarter total)")
    lines.append("first_td=NO_EVIDENCE (no posted price)")
    order = ["pass_yds", "rush_yds", "rec_yds", "receptions_q4", "rec_yds_q4"]
    for market in order:
        lines.append("")
        lines.append(f"## {market}")
        lines.extend(_table(sections.get(market, [])))
    lines.append("")
    lines.append(
        "STOP. Do not compose live tickets and do not save "
        f"prelock_{day}.json until the displayed lines are pasted."
    )
    return "\n".join(lines) + "\n"
