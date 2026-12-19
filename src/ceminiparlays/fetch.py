"""Map Odds API event-odds payloads onto the fill-in slate CSV."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ceminiparlays.io import LineRow, write_csv
from ceminiparlays.markets import is_banned_quarter_prop, is_td_market
from ceminiparlays.names import fold_name
from ceminiparlays.odds import devig_multiway
from ceminiparlays.book_team import canonical_team
from ceminiparlays.odds_api import (
    BOOKMAKER_TO_PLATFORM,
    MARKET_TO_STAT,
    select_bookmakers,
    team_code,
)
from ceminiparlays.roster import Roster, lookup_player


def load_fixture(path: Path) -> tuple[list[dict[str, Any]], dict[str, str]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    meta: dict[str, str] = {}
    if isinstance(raw, dict) and isinstance(raw.get("meta"), dict):
        meta = {str(key): str(value) for key, value in raw["meta"].items()}
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)], meta
    if isinstance(raw, dict):
        events = raw.get("events")
        if isinstance(events, list):
            return [item for item in events if isinstance(item, dict)], meta
        if "bookmakers" in raw:
            return [raw], meta
    raise ValueError(f"{path} is not an Odds API events fixture")


def _lookup(name: str, roster: Roster | None):
    if roster is None:
        return None
    stub = LineRow(
        slate_id="",
        platform="",
        player_name=name,
        player_key="",
        team="",
        opponent="",
        stat_type="",
        line=float("nan"),
        side="more",
        line_type="standard",
        captured_at="",
        displayed_multiplier=None,
        injury_status="",
        book_over=None,
        book_under=None,
    )
    return lookup_player(stub, roster)


def _team_opp(
    name: str,
    home: str,
    away: str,
    roster: Roster | None,
    team_by_key: dict[str, str] | None = None,
) -> tuple[str, str, str] | None:
    """Resolve ``(player_key, team, opp)`` for a prop row.

    ``None`` means the roster knows the player but places them on neither team in
    this game (a stale or corrupt roster entry). The caller drops the row instead
    of writing a half-populated ``opp`` (A-04). A player the roster does not know
    can take a team from ``team_by_key`` when that team is in the event.
    """

    found = _lookup(name, roster)
    if found is not None:
        team = found.team
        if team == home:
            return found.player_key, team, away
        if team == away:
            return found.player_key, team, home
        return None
    key = fold_name(name)
    cached = canonical_team((team_by_key or {}).get(key, ""))
    if cached == home:
        return key, cached, away
    if cached == away:
        return key, cached, home
    return key, "", ""


def _blank_row(
    *,
    slate_id: str,
    platform: str,
    player_name: str,
    player_key: str,
    team: str,
    opp: str,
    stat_type: str,
    captured_at: str,
    commence_time: str = "",
) -> dict[str, object]:
    return {
        "slate_id": slate_id,
        "platform": platform,
        "player_name": player_name,
        "player_key": player_key,
        "team": team,
        "opp": opp,
        "stat_type": stat_type,
        "line": "",
        "side": "more",
        "line_type": "standard",
        "captured_at": captured_at,
        "commence_time": commence_time,
        "injury_status": "",
        "book_over": "",
        "book_under": "",
        "leg_odds": "",
        "slip_odds": "",
        "slip_multiplier": "",
        "ticket_id": "",
        "fair_p": "",
        "contract_price": "",
        "ref_p": "",
        "ref_book_over": "",
        "ref_book_under": "",
    }


def _int_price(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _pair_two_way(outcomes: list[dict[str, Any]]) -> list[tuple[str, float, int | None, int | None]]:
    buckets: dict[tuple[str, float], dict[str, int]] = {}
    for outcome in outcomes:
        player = str(outcome.get("description") or "").strip()
        point = outcome.get("point")
        price = _int_price(outcome.get("price"))
        if not player or point is None or price is None:
            continue
        name = str(outcome.get("name") or "").strip().lower()
        bucket = buckets.setdefault((player, float(point)), {})
        if name in {"over", "more"}:
            bucket["over"] = price
        elif name in {"under", "less"}:
            bucket["under"] = price
    paired: list[tuple[str, float, int | None, int | None]] = []
    for (player, point), sides in buckets.items():
        # Underdog pick'em may post one side only; keep the row instead of dropping it.
        if "over" in sides or "under" in sides:
            paired.append((player, point, sides.get("over"), sides.get("under")))
    return paired


def _team_side(name: str, home: str, away: str) -> tuple[str, str] | None:
    team = team_code(name)
    if team == home:
        return home, away
    if team == away:
        return away, home
    return None


def _two_team_quotes(
    outcomes: list[dict[str, Any]], home: str, away: str
) -> dict[str, tuple[str, float | None, int]]:
    """Map each team code to ``(display_name, point, price)``."""

    quotes: dict[str, tuple[str, float | None, int]] = {}
    for outcome in outcomes:
        name = str(outcome.get("name") or "").strip()
        price = _int_price(outcome.get("price"))
        if not name or price is None:
            continue
        sides = _team_side(name, home, away)
        if sides is None:
            continue
        point = outcome.get("point")
        quotes[sides[0]] = (
            name,
            float(point) if point is not None else None,
            price,
        )
    return quotes


def _h2h_rows(
    outcomes: list[dict[str, Any]],
    *,
    home: str,
    away: str,
    slate_id: str,
    platform: str,
    captured_at: str,
    commence_time: str = "",
) -> list[dict[str, object]]:
    """Pair the two moneyline outcomes into ``book_over`` / ``book_under``.

    Each team's row carries its own price as ``book_over`` and the opponent's as
    ``book_under``, so the two-way de-vig yields that team's win probability. The
    raw implied probability is never written as ``fair_p`` (A-02).
    """

    quotes = _two_team_quotes(outcomes, home, away)
    rows: list[dict[str, object]] = []
    for team, opp in ((home, away), (away, home)):
        mine = quotes.get(team)
        theirs = quotes.get(opp)
        if mine is None or theirs is None:
            continue
        row = _blank_row(
            slate_id=slate_id,
            platform=platform,
            player_name=mine[0],
            player_key=fold_name(mine[0]),
            team=team,
            opp=opp,
            stat_type="moneyline",
            captured_at=captured_at,
            commence_time=commence_time,
        )
        row["leg_odds"] = mine[2]
        row["book_over"] = mine[2]
        row["book_under"] = theirs[2]
        rows.append(row)
    return rows


def _spread_rows(
    outcomes: list[dict[str, Any]],
    *,
    home: str,
    away: str,
    slate_id: str,
    platform: str,
    captured_at: str,
    commence_time: str = "",
) -> list[dict[str, object]]:
    """Pair the two spread outcomes for the home team.

    The home row keeps the posted home line and both prices; the away row mirrors
    it. Without the pair the row had no ``book_over`` / ``book_under`` and was
    dropped by ``evaluate_legs`` (A-10.5).
    """

    quotes = _two_team_quotes(outcomes, home, away)
    home_q = quotes.get(home)
    away_q = quotes.get(away)
    if home_q is None or away_q is None:
        return []
    rows: list[dict[str, object]] = []
    for team, opp, mine, theirs in (
        (home, away, home_q, away_q),
        (away, home, away_q, home_q),
    ):
        row = _blank_row(
            slate_id=slate_id,
            platform=platform,
            player_name=mine[0],
            player_key=fold_name(mine[0]),
            team=team,
            opp=opp,
            stat_type="spread",
            captured_at=captured_at,
            commence_time=commence_time,
        )
        row["line"] = mine[1] if mine[1] is not None else ""
        row["leg_odds"] = mine[2]
        row["book_over"] = mine[2]
        row["book_under"] = theirs[2]
        rows.append(row)
    return rows


def _pair_totals(outcomes: list[dict[str, Any]]) -> list[tuple[float, int, int]]:
    buckets: dict[float, dict[str, int]] = {}
    for outcome in outcomes:
        point = outcome.get("point")
        price = _int_price(outcome.get("price"))
        name = str(outcome.get("name") or "").strip().lower()
        if point is None or price is None:
            continue
        bucket = buckets.setdefault(float(point), {})
        if name in {"over", "more"}:
            bucket["over"] = price
        elif name in {"under", "less"}:
            bucket["under"] = price
    paired: list[tuple[float, int, int]] = []
    for point, sides in buckets.items():
        if "over" in sides and "under" in sides:
            paired.append((point, sides["over"], sides["under"]))
    return paired


def _total_rows(
    outcomes: list[dict[str, Any]],
    *,
    home: str,
    away: str,
    slate_id: str,
    platform: str,
    captured_at: str,
    commence_time: str = "",
    stat_type: str = "total",
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    player_name = f"{away}@{home} total"
    for point, over_price, under_price in _pair_totals(outcomes):
        row = _blank_row(
            slate_id=slate_id,
            platform=platform,
            player_name=player_name,
            player_key=fold_name(player_name),
            team=home,
            opp=away,
            stat_type=stat_type,
            captured_at=captured_at,
            commence_time=commence_time,
        )
        row["line"] = point
        row["book_over"] = over_price
        row["book_under"] = under_price
        rows.append(row)
    return rows


def _td_yes(outcomes: list[dict[str, Any]]) -> list[tuple[str, int]]:
    found: dict[str, int] = {}
    for outcome in outcomes:
        name = str(outcome.get("name") or "").strip().lower()
        if name != "yes":
            continue
        player = str(outcome.get("description") or "").strip()
        price = _int_price(outcome.get("price"))
        if player and price is not None:
            found[player] = price
    return list(found.items())


def _td_rows(
    outcomes: list[dict[str, Any]],
    *,
    stat: str,
    home: str,
    away: str,
    slate_id: str,
    platform: str,
    captured_at: str,
    commence_time: str,
    roster: Roster | None,
    notes: list[str],
) -> list[dict[str, object]]:
    """One row per player in the game's TD pool, with a pool-normalized ``ref_p``.

    A ``first_td`` / ``anytime_td`` "Yes" price is one-way; the raw implied
    probability already contains the whole pool overround, so it is never written
    as ``fair_p``. Every player's price is de-vigged against the pool instead. An
    ``anytime_td`` pool may be incomplete, so it takes a conservative haircut
    (A-02).
    """

    pool = _td_yes(outcomes)
    if not pool:
        return []
    hold = 0.15 if stat == "anytime_td" else 0.0
    result = devig_multiway([price for _player, price in pool], hold_pct=hold)
    rows: list[dict[str, object]] = []
    for (player_name, yes_price), fair_p in zip(pool, result.probs):
        resolved = _team_opp(player_name, home, away, roster)
        if resolved is None:
            notes.append(f"roster-event-mismatch:{player_name}")
            continue
        player_key, team, opp = resolved
        row = _blank_row(
            slate_id=slate_id,
            platform=platform,
            player_name=player_name,
            player_key=player_key,
            team=team,
            opp=opp,
            stat_type=stat,
            captured_at=captured_at,
            commence_time=commence_time,
        )
        row["leg_odds"] = yes_price
        row["ref_p"] = round(fair_p, 6)
        rows.append(row)
    return rows


def _pair_key(row: dict[str, object]) -> tuple[str, str, str]:
    return (
        str(row.get("player_name") or "").strip().lower(),
        str(row.get("stat_type") or ""),
        str(row.get("line") or ""),
    )


def _stamp_reference(
    rows: list[dict[str, object]], reference_book: str | None
) -> None:
    """Copy the reference book's quotes onto every other book's matching row.

    ``rank`` / ``compose`` filter to one platform before pricing, so a reference
    book's rows would be discarded. Carrying its quote as ``ref_book_over`` /
    ``ref_book_under`` (and ``ref_p`` for TD) keeps an independent fair value on
    the bet row.
    """

    if not reference_book:
        return
    index: dict[tuple[str, str, str], dict[str, object]] = {}
    for row in rows:
        if str(row.get("platform")) == reference_book:
            index[_pair_key(row)] = row
    for row in rows:
        if str(row.get("platform")) == reference_book:
            continue
        ref = index.get(_pair_key(row))
        if ref is None:
            continue
        if ref.get("book_over") not in ("", None):
            row["ref_book_over"] = ref.get("book_over")
        if ref.get("book_under") not in ("", None):
            row["ref_book_under"] = ref.get("book_under")
        if row.get("ref_p") in ("", None) and ref.get("ref_p") not in ("", None):
            row["ref_p"] = ref.get("ref_p")


def rows_from_events(
    events: list[dict[str, Any]],
    *,
    platform_filter: set[str] | None,
    roster: Roster | None,
    slate_id: str,
    captured_at: str,
    notes: list[str],
    reference_book: str | None = None,
    team_by_key: dict[str, str] | None = None,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    unknown_markets: set[str] = set()
    for event in events:
        home = team_code(str(event.get("home_team") or ""))
        away = team_code(str(event.get("away_team") or ""))
        commence_time = str(event.get("commence_time") or "").strip()
        event_ctx = {
            "home": home,
            "away": away,
            "slate_id": slate_id,
            "captured_at": captured_at,
            "commence_time": commence_time,
        }
        for book in select_bookmakers(list(event.get("bookmakers") or [])):
            rows.extend(
                _rows_from_book(
                    book,
                    event_ctx,
                    platform_filter=platform_filter,
                    roster=roster,
                    notes=notes,
                    team_by_key=team_by_key,
                    unknown_markets=unknown_markets,
                )
            )
    _stamp_reference(rows, reference_book)
    return rows


def _note_unknown_market(
    market: dict, unknown_markets: set[str], notes: list[str]
) -> None:
    market_key = str(market.get("key") or "")
    if market_key and market_key not in unknown_markets:
        unknown_markets.add(market_key)
        notes.append(f"no-odds-api-market:{market_key}")


def _rows_from_book(
    book: dict,
    event_ctx: dict[str, str],
    *,
    platform_filter: set[str] | None,
    roster: Roster | None,
    notes: list[str],
    team_by_key: dict[str, str] | None,
    unknown_markets: set[str],
) -> list[dict[str, object]]:
    """Every row one bookmaker posts for an event."""

    platform = BOOKMAKER_TO_PLATFORM.get(str(book.get("key") or ""))
    if platform is None:
        return []
    if platform_filter is not None and platform not in platform_filter:
        return []
    rows: list[dict[str, object]] = []
    for market in book.get("markets") or []:
        stat = MARKET_TO_STAT.get(str(market.get("key") or ""))
        if stat is None:
            _note_unknown_market(market, unknown_markets, notes)
            continue
        outcomes = [
            item for item in (market.get("outcomes") or []) if isinstance(item, dict)
        ]
        rows.extend(
            _rows_for_market(
                stat,
                outcomes,
                {**event_ctx, "platform": platform},
                roster=roster,
                notes=notes,
                team_by_key=team_by_key,
            )
        )
    return rows


def _rows_for_market(
    stat: str,
    outcomes: list[dict],
    ctx: dict[str, str],
    *,
    roster: Roster | None,
    notes: list[str],
    team_by_key: dict[str, str] | None,
) -> list[dict[str, object]]:
    """Dispatch one market onto its row builder."""

    if is_banned_quarter_prop(stat):
        notes.append(f"BANNED_QUARTER_PROP {stat}")
        return []
    if stat == "moneyline":
        return _h2h_rows(outcomes, **ctx)
    if stat == "spread":
        return _spread_rows(outcomes, **ctx)
    if stat in {"total", "total_q3"}:
        return _total_rows(outcomes, **ctx, stat_type=stat)
    if is_td_market(stat):
        return _td_rows(outcomes, stat=stat, **ctx, roster=roster, notes=notes)
    return _prop_rows(
        stat, outcomes, ctx, roster=roster, notes=notes, team_by_key=team_by_key
    )


def _prop_rows(
    stat: str,
    outcomes: list[dict],
    ctx: dict[str, str],
    *,
    roster: Roster | None,
    notes: list[str],
    team_by_key: dict[str, str] | None,
) -> list[dict[str, object]]:
    """One player prop row per paired two-way outcome."""

    rows: list[dict[str, object]] = []
    for player_name, point, over_price, under_price in _pair_two_way(outcomes):
        resolved = _team_opp(
            player_name, ctx["home"], ctx["away"], roster, team_by_key
        )
        if resolved is None:
            notes.append(f"roster-event-mismatch:{player_name}")
            continue
        player_key, team, opp = resolved
        row = _blank_row(
            slate_id=ctx["slate_id"],
            platform=ctx["platform"],
            player_name=player_name,
            player_key=player_key,
            team=team,
            opp=opp,
            stat_type=stat,
            captured_at=ctx["captured_at"],
            commence_time=ctx["commence_time"],
        )
        row["line"] = point
        row["book_over"] = "" if over_price is None else over_price
        row["book_under"] = "" if under_price is None else under_price
        if stat.endswith(("_q1", "_q2", "_q3", "_q4")):
            row["line_type"] = "quarter"
        rows.append(row)
    return rows


def write_fetch_csv(path: Path, rows: list[dict[str, object]], *, force: bool) -> None:
    from ceminiparlays.cli import SLATE_FIELDS

    if path.exists() and not force:
        raise ValueError(f"{path} exists; pass --force to overwrite")
    cleaned = [{field: row.get(field, "") for field in SLATE_FIELDS} for row in rows]
    write_csv(path, cleaned, SLATE_FIELDS)


def odds_cache_paths(directory: Path, day: str) -> tuple[Path, Path]:
    """Raw Odds API JSON and the normalized Hard Rock lines CSV for one slate."""

    folder = Path(directory)
    return folder / f"odds_api_{day}.json", folder / f"hardrock_lines_{day}.csv"


def team_map_from_roster_csv(path: Path) -> dict[str, str]:
    """Map ``fold_name`` to a team. A key that maps to two teams is omitted."""

    import csv

    groups: dict[str, set[str]] = {}
    with Path(path).open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            name = (row.get("player") or "").strip()
            team = canonical_team((row.get("team") or "").strip())
            if not name or not team:
                continue
            groups.setdefault(fold_name(name), set()).add(team)
    return {key: next(iter(teams)) for key, teams in groups.items() if len(teams) == 1}


def assert_cache_has_no_secret(text: str, secret: str) -> None:
    """Refuse a cache body that still contains the key or an apiKey field."""

    if secret and secret in text:
        raise ValueError("refusing to write an odds cache that contains the API key")
    lowered = text.lower()
    if "apikey=" in lowered or '"apikey"' in lowered:
        raise ValueError("refusing to write an odds cache that contains an API key field")


def write_hardrock_cache(
    directory: Path,
    day: str,
    payload: dict[str, Any],
    *,
    roster_csv: Path | None,
    secret: str,
    captured_at: str,
    force: bool,
) -> tuple[Path, Path, list[str]]:
    """Write the raw JSON and the lines CSV. The secret is checked, then discarded."""

    raw_path, csv_path = odds_cache_paths(directory, day)
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    notes = [str(item) for item in (payload.get("notes") or [])]
    team_by_key = None
    if roster_csv is not None and Path(roster_csv).is_file():
        team_by_key = team_map_from_roster_csv(Path(roster_csv))
    mismatch: list[str] = []
    rows = rows_from_events(
        [item for item in (payload.get("odds") or []) if isinstance(item, dict)],
        platform_filter={"hardrock"},
        roster=None,
        slate_id=day,
        captured_at=captured_at,
        notes=mismatch,
        team_by_key=team_by_key,
    )
    body = {
        "slate_date": day,
        "sport": payload.get("sport") or "",
        "bookmakers": payload.get("bookmakers") or "",
        "events": payload.get("events") or [],
        "odds": payload.get("odds") or [],
        "markets_requested": payload.get("markets_requested") or [],
        "markets_skipped": payload.get("markets_skipped") or [],
        "markets_returned": payload.get("markets_returned") or [],
        "credits": payload.get("credits") or {},
        "notes": notes + mismatch,
    }
    text = json.dumps(body, indent=2, sort_keys=True)
    assert_cache_has_no_secret(text, secret)
    raw_path.write_text(text + "\n", encoding="utf-8")
    write_fetch_csv(csv_path, rows, force=force or not csv_path.exists())
    return raw_path, csv_path, mismatch
