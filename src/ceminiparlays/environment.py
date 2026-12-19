"""Operator-typed game environment (Vegas ITT, roof, weather).

Never scraped. A missing file is an empty map so ``--environment`` stays
optional and the composer still works on lines alone.
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from ceminiparlays.roster import normalize_team

TRUTHY = {"1", "true", "yes", "y", "t", "exposed"}
_ODDS_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
#: Retractable roofs. ESPN's indoor flag does not say whether the roof is shut.
#: Allegiant Stadium (LV) is a fixed dome, not a retractable roof.
RETRACTABLE_VENUES = frozenset({"ATL", "ARI", "DAL", "HOU", "IND"})
FIXED_DOME_VENUES = frozenset({"LV", "DET", "NO", "MIN"})
ROOF_STATES = frozenset({"open", "closed", "fixed_dome", "outdoor", "unknown"})
CONFIRMED_ROOF_STATES = frozenset({"open", "closed"})
_RETRACTABLE_ROOF = frozenset(
    {
        "retractable",
        "retractable_open",
        "retractable_closed",
        "retractable-open",
        "retractable-closed",
    }
)
_DOME_ROOF = frozenset({"dome", "indoor", "fixed", "fixed_dome", "closed"})
_OUTDOOR_ROOF = frozenset({"outdoor", "open", "open_air", "semi_open"})


def _optional_float(value: str | None) -> float | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError as exc:
        # A non-blank, non-numeric cell is an operator typo (e.g. ``20mph``),
        # not "no value". Failing closed beats silently skipping the weather
        # gate for the whole game (A-11).
        raise ValueError(f"environment value is not numeric: {text!r}") from exc


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in TRUTHY


def _indoor_flag(value: str | None) -> bool | None:
    """ESPN indoor boolean. A blank cell is unknown, not outdoor."""

    text = (value or "").strip().lower()
    if not text:
        return None
    return text in TRUTHY


def home_team(game_id: str) -> str:
    """Home team from an ``AWAY@HOME`` game id. A blank id returns ``""``."""

    text = (game_id or "").strip()
    if "@" not in text:
        return ""
    return normalize_team(text.rsplit("@", 1)[-1])


def resolve_roof_state(
    *,
    game_id: str,
    roof: str,
    indoor: bool | None,
    typed: str,
) -> str:
    """Map a roof cell onto ``open``, ``closed``, ``fixed_dome``, ``outdoor``, or ``unknown``.

    A typed ``roof_state`` wins. That cell is the operator confirmation.
    A fixed dome (LV, DET, NO, MIN) is ``fixed_dome``. Allegiant Stadium is
    one of those domes. A retractable venue (ATL, ARI, DAL, HOU, IND) or a
    retractable roof token stays ``unknown`` until that confirmation, or
    until a pre-lock override file says ``open`` or ``closed``. ESPN's
    indoor flag does not confirm a retractable roof. A desk file that omits
    ``roof_state`` still resolves from the venue and the ``roof`` cell.
    """

    state = (typed or "").strip().lower()
    if state and state not in ROOF_STATES:
        names = ", ".join(sorted(ROOF_STATES))
        raise ValueError(f"roof_state must be one of {names}, got {state!r}")
    if state:
        return state
    roof_token = (roof or "").strip().lower()
    if home_team(game_id) in FIXED_DOME_VENUES:
        return "fixed_dome"
    if home_team(game_id) in RETRACTABLE_VENUES or roof_token in _RETRACTABLE_ROOF:
        return "unknown"
    if roof_token in _OUTDOOR_ROOF:
        return "outdoor"
    if roof_token in _DOME_ROOF or indoor is True:
        return "fixed_dome"
    if indoor is False:
        return "outdoor"
    return "unknown"


@dataclass(frozen=True)
class EnvRow:
    game_id: str
    team: str
    opponent: str
    implied_total: float | None = None
    spread: float | None = None
    roof: str = ""
    weather_exposed: bool = False
    wind_mph: float | None = None
    precip_pop: float | None = None
    #: Optional operator flag for a game with no first-touchdown prop. Blank
    #: (the default) leaves the leg eligible; ``none`` / ``no`` / ``false``
    #: (lower-cased) tells compose and rank to skip a ``first_td`` leg.
    first_td: str = ""
    #: ``open``, ``closed``, ``fixed_dome``, ``outdoor``, or ``unknown``.
    #: A retractable roof stays ``unknown`` until a confirmation is typed.
    roof_state: str = ""


#: Keyed by ``(team, opp)`` and by ``game_id`` (both the bare id and a
#: ``(game_id, "")`` tuple) so either lookup style works.
Environment = dict[tuple[str, str] | str, EnvRow]


def read_environment(path: Path | None) -> Environment:
    """Read ``environment.csv``. ``None`` returns ``{}``.

    An explicitly passed path that does not exist fails closed: a typo would
    otherwise skip the first_td, ITT, and weather gates silently (A-11).
    """

    if path is None:
        return {}
    resolved = Path(path)
    if not resolved.is_file():
        raise FileNotFoundError(f"environment file missing: {resolved}")
    out: Environment = {}
    with resolved.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for raw in reader:
            team = normalize_team(raw.get("team", ""))
            opponent = normalize_team(raw.get("opp", raw.get("opponent", "")))
            game_id = (raw.get("game_id") or "").strip()
            roof = (raw.get("roof") or "").strip().lower()
            first_td = (raw.get("first_td") or "").strip().lower()
            roof_state = resolve_roof_state(
                game_id=game_id,
                roof=roof,
                indoor=_indoor_flag(raw.get("indoor")),
                typed=raw.get("roof_state") or "",
            )
            row = EnvRow(
                game_id=game_id,
                team=team,
                opponent=opponent,
                implied_total=_optional_float(raw.get("implied_total")),
                spread=_optional_float(raw.get("spread")),
                roof=roof,
                weather_exposed=_truthy(raw.get("weather_exposed")),
                wind_mph=_optional_float(raw.get("wind_mph")),
                precip_pop=_optional_float(raw.get("precip_pop")),
                first_td=first_td,
                roof_state=roof_state,
            )
            if team and opponent:
                out[(team, opponent)] = row
            if game_id:
                # One game_id maps to two team rows; keep the first (away) so the
                # fallback key is stable. Per-team lookups stay authoritative.
                out.setdefault((game_id, ""), row)
                out.setdefault(game_id, row)
    return out


def _field(raw: object, *names: str) -> object:
    if isinstance(raw, dict):
        for name in names:
            value = raw.get(name)
            if value not in (None, ""):
                return value
        return ""
    for name in names:
        value = getattr(raw, name, None)
        if value not in (None, ""):
            return value
    return ""


def fill_environment_from_book_lines(
    environment: Environment,
    rows: Sequence[object],
) -> Environment:
    """Fill blank ``spread`` and ``implied_total`` from captured book rows.

    A typed cell stays as the operator left it. Implied team total is
    ``(game_total - team_spread) / 2``. A missing total or spread stays blank.
    This function does not invent a number the book did not post.
    """

    if not environment or not rows:
        return environment
    spreads, totals = _posted_lines(rows)
    if not spreads and not totals:
        return environment
    return _refresh_environment(environment, spreads, totals)


def _posted_lines(
    rows: Sequence[object],
) -> tuple[dict[tuple[str, str], float], dict[tuple[str, str], float]]:
    """Spreads and totals as posted, keyed by the team pair."""

    spreads: dict[tuple[str, str], float] = {}
    totals: dict[tuple[str, str], float] = {}
    for raw in rows:
        parsed = _posted_row(raw)
        if parsed is None:
            continue
        stat, team, opponent, line = parsed
        pair = (team, opponent)
        if stat == "spread":
            spreads.setdefault(pair, line)
        elif stat in {"total", "totals", "game_total"}:
            totals.setdefault(pair, line)
            totals.setdefault((opponent, team), line)
    return spreads, totals


def _posted_row(
    raw: object,
) -> tuple[str, str, str, float] | None:
    """``(stat, team, opponent, line)``, or None when the row cannot be read."""

    stat = str(_field(raw, "stat_type", "market") or "").strip().lower()
    team = normalize_team(str(_field(raw, "team") or ""))
    opponent = normalize_team(str(_field(raw, "opponent", "opp") or ""))
    raw_line = _field(raw, "line")
    try:
        line = _optional_float(str(raw_line) if raw_line != "" else "")
    except ValueError:
        return None
    if not team or not opponent or line is None:
        return None
    return stat, team, opponent, line


def _filled_row(
    row: EnvRow,
    spreads: dict[tuple[str, str], float],
    totals: dict[tuple[str, str], float],
    implieds: dict[tuple[str, str], float] | None = None,
) -> EnvRow:
    """The row with a blank spread or implied total filled, when a source posted it.

    A typed cell stays. An odds file may post ``implied_total`` directly.
    When that cell is blank, implied team total is ``(over_under - spread) / 2``.
    """

    pair = (normalize_team(row.team), normalize_team(row.opponent))
    spread = row.spread if row.spread is not None else spreads.get(pair)
    implied = row.implied_total
    if implied is None and implieds is not None:
        implied = implieds.get(pair)
    total = totals.get(pair)
    if implied is None and spread is not None and total is not None:
        implied = (float(total) - float(spread)) / 2.0
    if spread == row.spread and implied == row.implied_total:
        return row
    return EnvRow(
        game_id=row.game_id,
        team=row.team,
        opponent=row.opponent,
        implied_total=implied,
        spread=spread,
        roof=row.roof,
        weather_exposed=row.weather_exposed,
        wind_mph=row.wind_mph,
        precip_pop=row.precip_pop,
        first_td=row.first_td,
        roof_state=row.roof_state,
    )


def _refresh_environment(
    environment: Environment,
    spreads: dict[tuple[str, str], float],
    totals: dict[tuple[str, str], float],
    implieds: dict[tuple[str, str], float] | None = None,
) -> Environment:
    updated = dict(environment)
    for key, row in list(environment.items()):
        if isinstance(key, tuple) and len(key) == 2 and key[0] and key[1]:
            updated[key] = _filled_row(row, spreads, totals, implieds)
    for key, row in list(environment.items()):
        if isinstance(key, tuple) and len(key) == 2 and key[1] == "":
            updated[key] = updated.get(
                (row.team, row.opponent),
                _filled_row(row, spreads, totals, implieds),
            )
        elif isinstance(key, str):
            updated[key] = updated.get(
                (row.team, row.opponent),
                _filled_row(row, spreads, totals, implieds),
            )
    return updated


def discover_environment_odds(environment_path: Path | None) -> Path | None:
    """Find ``environment_odds_YYYY-MM-DD.csv`` beside the environment file.

    A date in the file name selects that odds file. With no date, one sibling
    odds file is used. Two or more siblings are not a guess. A missing file
    returns ``None``. This function does not read the network.
    """

    if environment_path is None:
        return None
    path = Path(environment_path)
    parent = path.parent
    dates = _ODDS_DATE.findall(path.name)
    if dates:
        candidate = parent / f"environment_odds_{dates[-1]}.csv"
        return candidate if candidate.is_file() else None
    if not parent.is_dir():
        return None
    matches = sorted(
        item for item in parent.glob("environment_odds_*.csv") if item.is_file()
    )
    if len(matches) == 1:
        return matches[0]
    return None


def fill_environment_from_odds_csv(
    environment: Environment,
    odds_csv_path: Path | None,
) -> Environment:
    """Fill blank ``spread`` and ``implied_total`` from an operator odds CSV.

    Columns are ``team``, ``opp``, ``spread``, ``implied_total``, and
    ``over_under``. A typed cell stays. A missing file returns the environment
    unchanged. This function does not scrape and does not invent a number.
    """

    if not environment or odds_csv_path is None:
        return environment
    path = Path(odds_csv_path)
    if not path.is_file():
        return environment
    spreads, totals, implieds = _odds_lines(path)
    if not spreads and not totals and not implieds:
        return environment
    return _refresh_environment(environment, spreads, totals, implieds)


def _odds_lines(
    path: Path,
) -> tuple[
    dict[tuple[str, str], float],
    dict[tuple[str, str], float],
    dict[tuple[str, str], float],
]:
    """Spreads, game totals, and implied totals from an odds CSV."""

    spreads: dict[tuple[str, str], float] = {}
    totals: dict[tuple[str, str], float] = {}
    implieds: dict[tuple[str, str], float] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for raw in reader:
            team = normalize_team(raw.get("team") or "")
            opponent = normalize_team(raw.get("opp") or raw.get("opponent") or "")
            if not team or not opponent:
                continue
            pair = (team, opponent)
            spread = _optional_float(raw.get("spread"))
            implied = _optional_float(raw.get("implied_total"))
            total = _optional_float(raw.get("over_under") or raw.get("total"))
            if spread is not None:
                spreads[pair] = spread
            if implied is not None:
                implieds[pair] = implied
            if total is not None:
                totals[pair] = total
                totals[(opponent, team)] = total
    return spreads, totals, implieds


def env_for(
    environment: Environment | None,
    team: str,
    opponent: str = "",
    game_id: str = "",
) -> EnvRow | None:
    """Look up one team-game by ``(team, opp)`` first, then by ``game_id``."""

    if not environment:
        return None
    team_key = normalize_team(team)
    opp_key = normalize_team(opponent)
    for key in ((team_key, opp_key), (game_id, ""), game_id):
        if not key or not key[0]:
            continue
        row = environment.get(key)
        if row is not None:
            return row
    return None


def missing_env_games(
    games: Sequence[object],
    environment: Environment,
) -> list[str]:
    """Return ``{away}@{home}`` ids missing either team's env row.

    An empty environment is not a warning: a missing file is skip, same as
    compose. Does not invent ITT.
    """

    if not environment:
        return []
    missing: list[str] = []
    for game in games:
        away = getattr(game, "away", "")
        home = getattr(game, "home", "")
        if (
            env_for(environment, away, home) is None
            or env_for(environment, home, away) is None
        ):
            missing.append(f"{away}@{home}")
    return missing


def env_rows_for_games(
    environment: Environment,
    games: set[tuple[str, ...]],
) -> list[EnvRow]:
    """Unique env rows whose ``(team, opp)`` game is in ``games``.

    ``games`` is a set of ``tuple(sorted({team, opp}))`` keys from composed
    tickets. Empty ``games`` returns ``[]``.
    """

    if not environment or not games:
        return []
    seen: set[tuple[str, str]] = set()
    rows: list[EnvRow] = []
    for row in environment.values():
        if not isinstance(row, EnvRow):
            continue
        key = (row.team, row.opponent)
        if not row.team or not row.opponent or key in seen:
            continue
        if tuple(sorted({row.team, row.opponent})) not in games:
            continue
        seen.add(key)
        rows.append(row)
    rows.sort(key=lambda item: (item.game_id, item.team, item.opponent))
    return rows


ENV_CSV_FIELDS = [
    "game_id",
    "team",
    "opp",
    "implied_total",
    "spread",
    "roof",
    "weather_exposed",
    "wind_mph",
    "precip_pop",
    "first_td",
    "roof_state",
]


def _cell_float(value: float | None) -> str:
    if value is None:
        return ""
    text = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return text if text not in {"", "-0"} else "0"


def team_env_rows(environment: Environment) -> list[EnvRow]:
    """One row per ``(team, opp)`` key, in stable order."""

    rows: list[EnvRow] = []
    seen: set[tuple[str, str]] = set()
    for key, row in environment.items():
        if not (isinstance(key, tuple) and len(key) == 2 and key[0] and key[1]):
            continue
        pair = (row.team, row.opponent)
        if pair in seen:
            continue
        seen.add(pair)
        rows.append(row)
    rows.sort(key=lambda item: (item.game_id, item.team, item.opponent))
    return rows


def incomplete_env_labels(environment: Environment) -> list[str]:
    """Labels for team rows that still have a null spread or implied total."""

    labels: list[str] = []
    for row in team_env_rows(environment):
        missing: list[str] = []
        if row.implied_total is None:
            missing.append("implied_total")
        if row.spread is None:
            missing.append("spread")
        if missing:
            labels.append(
                f"{row.team} vs {row.opponent} null {','.join(missing)}"
            )
    return labels


def require_complete_env_odds(environment: Environment) -> None:
    """Fail closed when a slate team still has a null spread or implied total.

    The caller must not write ``compose_itt.json`` after this raises.
    """

    labels = incomplete_env_labels(environment)
    if not labels:
        return
    detail = "; ".join(labels)
    raise ValueError(
        "ENV_ODDS_INCOMPLETE: "
        f"{detail}. compose_itt.json was not written."
    )


def write_env_status(path: Path, environment: Environment, slate_date: str) -> None:
    """Write the pre-lock status file. ``blank`` lists any null spread or ITT."""

    rows = team_env_rows(environment)
    games = {
        tuple(sorted((row.team, row.opponent)))
        for row in rows
        if row.team and row.opponent
    }
    payload = {
        "slate_date": slate_date,
        "complete": not incomplete_env_labels(environment),
        "games": len(games),
        "blank": incomplete_env_labels(environment),
    }
    resolved = Path(path)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def write_environment(path: Path, environment: Environment) -> None:
    """Write team rows. Roof, wind, precip, and first_td stay on the row."""

    resolved = Path(path)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    with resolved.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=ENV_CSV_FIELDS, lineterminator="\n")
        writer.writeheader()
        for row in team_env_rows(environment):
            writer.writerow(
                {
                    "game_id": row.game_id,
                    "team": row.team,
                    "opp": row.opponent,
                    "implied_total": _cell_float(row.implied_total),
                    "spread": _cell_float(row.spread),
                    "roof": row.roof,
                    "weather_exposed": "true" if row.weather_exposed else "false",
                    "wind_mph": _cell_float(row.wind_mph),
                    "precip_pop": _cell_float(row.precip_pop),
                    "first_td": row.first_td,
                    "roof_state": row.roof_state,
                }
            )


def merge_environment_odds(
    env_csv: Path,
    odds_csv: Path | None,
    *,
    require: bool = False,
) -> Environment:
    """Fill blank spread and implied total. A typed cell and the roof stay.

    Team codes are normalized (``JAC`` matches ``JAX``). ``require`` fails
    when any team row is still blank after the fill.
    """

    environment = read_environment(env_csv)
    filled = fill_environment_from_odds_csv(environment, odds_csv)
    if require:
        require_complete_env_odds(filled)
    return filled


def write_compose_itt(
    path: Path,
    *,
    captured_at: str,
    source: str,
    rows: list[EnvRow],
) -> None:
    """Write the bet-time ITT snapshot. Never rewrite from box scores."""

    payload = {
        "captured_at": captured_at,
        "source": source,
        "rows": [
            {
                "team": row.team,
                "opp": row.opponent,
                "game_id": row.game_id,
                "implied_total": row.implied_total,
                "spread": row.spread,
                "roof": row.roof,
                "weather_exposed": row.weather_exposed,
                "wind_mph": row.wind_mph,
                "precip_pop": row.precip_pop,
                "first_td": row.first_td,
                "roof_state": row.roof_state,
            }
            for row in rows
        ],
    }
    resolved = Path(path)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class RoofOverride:
    """One confirmed open or closed roof from the pre-lock override file."""

    roof_state: str
    team: str = ""
    opponent: str = ""
    game_id: str = ""


def unknown_roof_warnings(environment: Environment) -> list[str]:
    """One pre-lock warning per slate game whose roof is still unknown."""

    notes: list[str] = []
    seen: set[str] = set()
    for row in team_env_rows(environment):
        if row.roof_state != "unknown":
            continue
        label = row.game_id or f"{row.team}@{row.opponent}"
        if label in seen:
            continue
        seen.add(label)
        notes.append(
            f"ROOF_STATE_UNKNOWN: {label} roof_state=unknown. "
            "Confirm open or closed before lock."
        )
    return notes


def read_roof_overrides(path: Path) -> list[RoofOverride]:
    """Read confirmed ``open`` or ``closed`` rows. Any other state fails closed."""

    resolved = Path(path)
    if not resolved.is_file():
        raise FileNotFoundError(f"roof override file missing: {resolved}")
    found: list[RoofOverride] = []
    with resolved.open(newline="", encoding="utf-8") as handle:
        for raw in csv.DictReader(handle):
            state = (raw.get("roof_state") or "").strip().lower()
            if state not in CONFIRMED_ROOF_STATES:
                raise ValueError(
                    f"roof override must be open or closed, got {state!r}"
                )
            found.append(
                RoofOverride(
                    roof_state=state,
                    team=normalize_team(raw.get("team") or ""),
                    opponent=normalize_team(raw.get("opp") or raw.get("opponent") or ""),
                    game_id=(raw.get("game_id") or "").strip(),
                )
            )
    return found


def _override_state(row: EnvRow, overrides: list[RoofOverride]) -> str | None:
    for item in overrides:
        if item.game_id and item.game_id == row.game_id:
            return item.roof_state
        pair = item.team and item.opponent
        if pair and item.team == row.team and item.opponent == row.opponent:
            return item.roof_state
    return None


def apply_roof_overrides(
    environment: Environment,
    overrides: list[RoofOverride],
) -> Environment:
    """Replace ``roof_state`` where the override file confirms open or closed.

    A retractable venue with no matching row stays ``unknown``.
    """

    if not environment or not overrides:
        return environment
    updated = dict(environment)
    for key, row in list(environment.items()):
        if not isinstance(row, EnvRow):
            continue
        state = _override_state(row, overrides)
        if state is None or state == row.roof_state:
            continue
        updated[key] = replace(row, roof_state=state)
    return updated
