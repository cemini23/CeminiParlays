"""Licensed The Odds API client (stdlib urllib only).

Book HTML scrapers are out of scope. ``urllib.request`` is also allowed in
``hardrock_book.py``, which reads the public Hard Rock odds API. See canon C3.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from zoneinfo import ZoneInfo

from ceminiparlays.markets import is_banned_quarter_prop
from ceminiparlays.payouts import normalize_platform
from ceminiparlays.resources import read_config_text
from ceminiparlays.roster import normalize_team

API_HOST = "https://api.the-odds-api.com"
DEFAULT_TIMEOUT = 30
DEFAULT_REGIONS = "us,us2"
SPORT_KEYS = {"nfl": "americanfootball_nfl"}
BOOKMAKER_TO_PLATFORM = {
    "fanduel": "fanduel",
    "draftkings": "draftkings",
    "betmgm": "betmgm",
    "pinnacle": "pinnacle",
    "betrivers": "betrivers",
    "hardrockbet": "hardrock",
    "hardrockbet_fl": "hardrock",
    "underdog": "underdog",
}
MARKET_TO_STAT = {
    "player_pass_yds": "pass_yds",
    "player_rush_yds": "rush_yds",
    "player_reception_yds": "rec_yds",
    "player_receptions": "receptions",
    "player_receptions_q4": "receptions_q4",
    "player_pass_interceptions": "interceptions",
    "player_rush_attempts": "rush_att",
    "player_pass_tds": "pass_tds",
    "player_1st_td": "first_td",
    "player_anytime_td": "anytime_td",
    "h2h": "moneyline",
    "spreads": "spread",
    "totals": "total",
    "totals_q3": "total_q3",
}
STAT_TO_MARKET = {stat: market for market, stat in MARKET_TO_STAT.items()}
FETCH_BOOKS = ("hardrock", "fanduel", "draftkings", "betmgm", "pinnacle", "betrivers", "underdog")
#: The Odds API region each non-default book needs, added only when requested so
#: default fetches stay on us,us2 and do not spend extra region credits.
PLATFORM_REGIONS = {"underdog": "us_dfs", "pinnacle": "eu"}
CREDIT_HEADERS = ("x-requests-remaining", "x-requests-used", "x-requests-last")
HARDROCK_BOOKS = "hardrockbet_fl,hardrockbet"
NIGHT_MATCHUPS = frozenset({("BUF", "GB"), ("PIT", "JAX")})
FEATURED_MARKETS = frozenset({"h2h", "spreads", "totals"})
SCORED_MARKET_ORDER = (
    "player_pass_yds",
    "player_rush_yds",
    "player_reception_yds",
    "player_receptions",
    "player_pass_tds",
    "player_rush_attempts",
    "player_pass_interceptions",
    "player_anytime_td",
    "player_1st_td",
    "player_receptions_q4",
    "totals_q3",
)
QUARTER_MARKET_KEYS = ("player_receptions_q4", "totals_q3")
CORE_PROP_MARKETS = tuple(key for key in SCORED_MARKET_ORDER if key not in QUARTER_MARKET_KEYS)

#: Multi-book market-anchored pull: full-game props plus alternates.
#: Quarter props stay permanently blocked.
MULTI_BOOK_REGIONS = "us,us2,eu,uk"
MULTI_BOOK_MARKETS = (
    "player_pass_yds",
    "player_rush_yds",
    "player_reception_yds",
    "player_receptions",
    "player_anytime_td",
    "player_pass_yds_alternate",
    "player_rush_yds_alternate",
    "player_reception_yds_alternate",
    "player_receptions_alternate",
    "player_anytime_td_alternate",
)
MULTI_BOOK_BOOKMAKERS = (
    "pinnacle",
    "circa",
    "fanduel",
    "draftkings",
    "betmgm",
    "betrivers",
    "williamhill_us",
    "caesars",
    "hardrockbet",
    "hardrockbet_fl",
)


def _load_team_names() -> dict[str, str]:
    raw = json.loads(read_config_text("nfl_teams.json"))
    return {str(name): normalize_team(str(code)) for name, code in raw.items()}


TEAM_NAMES = _load_team_names()
_TEAM_NAMES_LOWER = {name.lower(): code for name, code in TEAM_NAMES.items()}


def resolve_api_key() -> str:
    key = os.environ.get("THE_ODDS_API_KEY", "").strip()
    if not key:
        raise ValueError("THE_ODDS_API_KEY is unset")
    return key


def redact_url(url: str) -> str:
    """Strip ``apiKey`` query parameters before any print."""

    parsed = urlparse(url)
    kept = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key.lower() != "apikey"]
    return urlunparse(parsed._replace(query=urlencode(kept)))


def team_code(full_name: str) -> str:
    text = (full_name or "").strip()
    if not text:
        return ""
    if text in TEAM_NAMES:
        return TEAM_NAMES[text]
    mapped = _TEAM_NAMES_LOWER.get(text.lower())
    if mapped:
        return mapped
    return normalize_team(text)


def select_bookmakers(bookmakers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop ``hardrockbet`` when ``hardrockbet_fl`` is present for the same event."""

    keys = {str(book.get("key") or "") for book in bookmakers}
    drop = {"hardrockbet"} if "hardrockbet_fl" in keys and "hardrockbet" in keys else set()
    return [book for book in bookmakers if str(book.get("key") or "") not in drop]


def bookmakers_for_platforms(platforms: Iterable[str]) -> list[str]:
    wanted = {normalize_platform(token) for token in platforms}
    out: list[str] = []
    for key, platform in BOOKMAKER_TO_PLATFORM.items():
        if platform in wanted and key not in out:
            out.append(key)
    return out


def parse_books(value: str | None) -> list[str]:
    if value is None:
        return ["hardrock", "fanduel", "draftkings"]
    tokens: list[str] = []
    for part in value.split(","):
        token = normalize_platform(part)
        if not token:
            continue
        if token not in FETCH_BOOKS:
            raise ValueError(
                f"unknown --books token(s): {token}; legal: {', '.join(FETCH_BOOKS)}"
            )
        if token not in tokens:
            tokens.append(token)
    if not tokens:
        raise ValueError("no --books tokens")
    return tokens


def regions_for_platforms(base_regions: str, platforms: Iterable[str]) -> str:
    """Add the extra region a requested book needs, keeping base order and uniqueness."""

    regions = [token.strip() for token in (base_regions or "").split(",") if token.strip()]
    wanted = {normalize_platform(token) for token in platforms}
    for platform, region in PLATFORM_REGIONS.items():
        if platform in wanted and region not in regions:
            regions.append(region)
    return ",".join(regions)


def parse_fetch_date(value: str | None, *, tzinfo: timezone | ZoneInfo | None = None) -> date:
    if not value:
        return datetime.now(tzinfo or timezone.utc).date()
    return date.fromisoformat(value)


def utc_day_window(day: date) -> tuple[str, str]:
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    return (
        start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        end.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def et_slate_window(day: date) -> tuple[str, str]:
    """America/New_York midnight→midnight for ``day``, formatted as UTC ``...Z``.

    DST offset comes from ``zoneinfo``, not a hard-coded −4/−5.
    """

    eastern = ZoneInfo("America/New_York")
    start_et = datetime(day.year, day.month, day.day, tzinfo=eastern)
    end_et = start_et + timedelta(days=1)
    start = start_et.astimezone(timezone.utc)
    end = end_et.astimezone(timezone.utc)
    return (
        start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        end.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def sport_key_for(sport: str) -> str:
    key = SPORT_KEYS.get((sport or "").strip().lower())
    if not key:
        raise ValueError(f"unknown --sport {sport}")
    return key


def events_url(sport_key: str, commence_from: str, commence_to: str, api_key: str) -> str:
    query = urlencode(
        {
            "commenceTimeFrom": commence_from,
            "commenceTimeTo": commence_to,
            "apiKey": api_key,
        }
    )
    return f"{API_HOST}/v4/sports/{sport_key}/events?{query}"


def event_odds_url(
    sport_key: str,
    event_id: str,
    *,
    regions: str,
    markets: str,
    bookmakers: str,
    api_key: str,
) -> str:
    query = urlencode(
        {
            "regions": regions,
            "markets": markets,
            "bookmakers": bookmakers,
            "oddsFormat": "american",
            "apiKey": api_key,
        }
    )
    return f"{API_HOST}/v4/sports/{sport_key}/events/{event_id}/odds?{query}"


def _credit_headers(headers: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for key in CREDIT_HEADERS:
        value = headers.get(key) if headers is not None else None
        out[key] = "" if value is None else str(value)
    return out


def get_json(
    url: str,
    *,
    opener: Any | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    sleeper: Any | None = None,
    headers: dict[str, str] | None = None,
    _retried: bool = False,
) -> tuple[object, dict[str, str]]:
    """GET JSON via stdlib urllib. Returns payload plus credit headers.

    ``headers`` carries ``x-api-key`` for new calls so the key is not in the
    URL. This function does not print the URL or the headers.
    """

    handle = opener or urllib.request.build_opener()
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with handle.open(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
            return payload, _credit_headers(response.headers)
    except urllib.error.HTTPError as exc:
        if exc.code == 429 and not _retried:
            exc.close()
            (sleeper or time.sleep)(2)
            return get_json(
                url,
                opener=opener,
                timeout=timeout,
                sleeper=sleeper,
                headers=headers,
                _retried=True,
            )
        raise ValueError(f"Odds API HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise ValueError("Odds API request failed") from exc


def pull_event_odds(
    sport_key: str,
    *,
    commence_from: str,
    commence_to: str,
    regions: str,
    markets: str,
    bookmakers: str,
    api_key: str,
    opener: Any | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """GET the day's events, then per-event player-prop odds. No polling."""

    events_payload, headers = get_json(
        events_url(sport_key, commence_from, commence_to, api_key),
        opener=opener,
        timeout=timeout,
    )
    if not isinstance(events_payload, list):
        raise ValueError("Odds API events payload is not a list")
    out: list[dict[str, Any]] = []
    for event in events_payload:
        if not isinstance(event, dict):
            continue
        event_id = str(event.get("id") or "")
        if not event_id:
            continue
        payload, headers = get_json(
            event_odds_url(
                sport_key,
                event_id,
                regions=regions,
                markets=markets,
                bookmakers=bookmakers,
                api_key=api_key,
            ),
            opener=opener,
            timeout=timeout,
        )
        if isinstance(payload, dict):
            out.append(payload)
    return out, headers


def _api_headers(api_key: str) -> dict[str, str]:
    return {"x-api-key": api_key}


def public_events_url(sport_key: str, commence_from: str, commence_to: str) -> str:
    """Events URL with no API key. The caller sends the key in a header."""

    query = urlencode(
        {
            "commenceTimeFrom": commence_from,
            "commenceTimeTo": commence_to,
            "dateFormat": "iso",
        }
    )
    return f"{API_HOST}/v4/sports/{sport_key}/events?{query}"


def markets_catalog_url(sport_key: str, event_id: str, bookmakers: str) -> str:
    """One-credit market catalog. No regions, so two books count as one group."""

    query = urlencode(
        {
            "bookmakers": bookmakers,
            "dateFormat": "iso",
        }
    )
    return f"{API_HOST}/v4/sports/{sport_key}/events/{event_id}/markets?{query}"


def public_event_odds_url(
    sport_key: str,
    event_id: str,
    *,
    markets: str,
    bookmakers: str,
) -> str:
    """Event odds with no regions and no API key in the query."""

    query = urlencode(
        {
            "bookmakers": bookmakers,
            "markets": markets,
            "oddsFormat": "american",
            "dateFormat": "iso",
        }
    )
    return f"{API_HOST}/v4/sports/{sport_key}/events/{event_id}/odds?{query}"


def _kickoff_et(event: dict[str, Any]) -> datetime | None:
    text = str(event.get("commence_time") or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(ZoneInfo("America/New_York"))


def _event_pair(event: dict[str, Any]) -> tuple[str, str]:
    return team_code(str(event.get("away_team") or "")), team_code(str(event.get("home_team") or ""))


def is_sunday_daytime(
    event: dict[str, Any],
    slate: date,
    *,
    cutoff_hour: int = 19,
) -> bool:
    """True for a kickoff on ``slate`` before the cutoff, excluding night pairs."""

    kickoff = _kickoff_et(event)
    if kickoff is None or kickoff.date() != slate or kickoff.hour >= cutoff_hour:
        return False
    return _event_pair(event) not in NIGHT_MATCHUPS


def daytime_nfl_events(
    events: list[object],
    slate: date,
    *,
    cutoff_hour: int = 19,
) -> list[dict[str, Any]]:
    """Keep Sunday daytime games. Sunday night and Monday night pairs drop."""

    kept: list[dict[str, Any]] = []
    for event in events:
        if isinstance(event, dict) and is_sunday_daytime(event, slate, cutoff_hour=cutoff_hour):
            kept.append(event)
    kept.sort(key=lambda event: str(event.get("commence_time") or ""))
    return kept


def catalog_market_keys(payload: object) -> list[str]:
    """Market keys from one catalog payload. Prefer ``hardrockbet_fl`` when it has keys."""

    if not isinstance(payload, dict):
        return []
    by_book: dict[str, list[str]] = {}
    for book in payload.get("bookmakers") or []:
        if not isinstance(book, dict):
            continue
        keys: list[str] = []
        for market in book.get("markets") or []:
            if isinstance(market, str) and market:
                keys.append(market)
            elif isinstance(market, dict) and market.get("key"):
                keys.append(str(market["key"]))
        by_book[str(book.get("key") or "")] = keys
    if by_book.get("hardrockbet_fl"):
        return by_book["hardrockbet_fl"]
    ordered: list[str] = []
    for book_key in ("hardrockbet",):
        for key in by_book.get(book_key, []):
            if key not in ordered:
                ordered.append(key)
    if ordered:
        return ordered
    for keys in by_book.values():
        for key in keys:
            if key not in ordered:
                ordered.append(key)
    return ordered


def _is_scored_prop(market_key: str) -> bool:
    stat = MARKET_TO_STAT.get(market_key)
    return stat is not None and stat not in {"moneyline", "spread", "total"}


def select_scored_markets(keys: list[str]) -> tuple[list[str], list[str]]:
    """Scored prop keys from the catalog. Quarter keys are never requested."""

    present = set(keys)
    requested: list[str] = []
    for key in SCORED_MARKET_ORDER:
        if key in QUARTER_MARKET_KEYS or is_banned_quarter_prop(key):
            continue
        if key in present and _is_scored_prop(key):
            requested.append(key)
    for key in keys:
        stat = MARKET_TO_STAT.get(key, key)
        if key in QUARTER_MARKET_KEYS or is_banned_quarter_prop(str(stat)):
            continue
        if _is_scored_prop(key) and key not in requested:
            requested.append(key)
    skipped = list(QUARTER_MARKET_KEYS)
    return requested, skipped


def markets_for_budget(markets: list[str], remaining: int | None, n_events: int) -> list[str]:
    """Keep a prefix whose worst-case cost fits the remaining credits.

    One event odds call costs the number of unique markets that return, times
    one region when ``regions`` is omitted. The worst case is every requested
    market returning on every event.
    """

    if remaining is None or n_events <= 0:
        return list(markets)
    if remaining <= 0:
        return []
    kept: list[str] = []
    for key in markets:
        if n_events * (len(kept) + 1) <= remaining:
            kept.append(key)
    return kept


def _remaining_credits(headers: dict[str, str]) -> int | None:
    try:
        return int(str(headers.get("x-requests-remaining") or ""))
    except ValueError:
        return None


def markets_with_outcomes(events: list[dict[str, Any]]) -> list[str]:
    """Hard Rock market keys that came back with at least one outcome."""

    found: list[str] = []
    for event in events:
        books = select_bookmakers(list(event.get("bookmakers") or []))
        for book in books:
            if str(book.get("key") or "") not in {"hardrockbet_fl", "hardrockbet"}:
                continue
            for market in book.get("markets") or []:
                if not isinstance(market, dict):
                    continue
                key = str(market.get("key") or "")
                outcomes = market.get("outcomes") or []
                if key and outcomes and key not in found:
                    found.append(key)
    return found


def pull_hardrock_daytime(
    slate: date,
    api_key: str,
    *,
    opener: Any | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    cutoff_hour: int = 19,
    sport_key: str = "americanfootball_nfl",
) -> dict[str, Any]:
    """Free events, one market catalog, then scored Hard Rock odds for daytime games.

    The API key is sent as ``x-api-key``. It is not put in a URL and it is not
    copied into the returned dict. A catalog failure falls back to the core
    prop list and skips quarter keys instead of sending a key that can 422.
    """

    if not api_key.strip():
        raise ValueError("THE_ODDS_API_KEY is unset")
    headers = _api_headers(api_key)
    start, end = et_slate_window(slate)
    events_payload, credit_headers = get_json(
        public_events_url(sport_key, start, end),
        opener=opener,
        timeout=timeout,
        headers=headers,
    )
    if not isinstance(events_payload, list):
        raise ValueError("Odds API events payload is not a list")
    daytime = daytime_nfl_events(events_payload, slate, cutoff_hour=cutoff_hour)
    notes: list[str] = []
    requested: list[str] = []
    skipped: list[str] = list(QUARTER_MARKET_KEYS)
    odds: list[dict[str, Any]] = []
    remaining = _remaining_credits(credit_headers)
    if not daytime:
        notes.append("daytime_events=0")
    elif remaining is not None and remaining < 1:
        notes.append("credits_stop_before_catalog")
    else:
        catalog_id = str(daytime[0].get("id") or "")
        try:
            catalog_payload, credit_headers = get_json(
                markets_catalog_url(sport_key, catalog_id, HARDROCK_BOOKS),
                opener=opener,
                timeout=timeout,
                headers=headers,
            )
        except ValueError:
            requested = list(CORE_PROP_MARKETS)
            skipped = list(QUARTER_MARKET_KEYS)
            notes.append("markets_catalog=failed; quarter markets skipped")
        else:
            requested, skipped = select_scored_markets(catalog_market_keys(catalog_payload))
            if not requested:
                notes.append("markets_catalog=no scored props")
        remaining = _remaining_credits(credit_headers)
        affordable = markets_for_budget(requested, remaining, len(daytime))
        if len(affordable) < len(requested):
            dropped = [key for key in requested if key not in affordable]
            notes.append("markets_shrunk_for_credits=" + ",".join(dropped))
            requested = affordable
        if requested:
            market_text = ",".join(requested)
            for event in daytime:
                event_id = str(event.get("id") or "")
                if not event_id:
                    continue
                try:
                    payload, credit_headers = get_json(
                        public_event_odds_url(
                            sport_key,
                            event_id,
                            markets=market_text,
                            bookmakers=HARDROCK_BOOKS,
                        ),
                        opener=opener,
                        timeout=timeout,
                        headers=headers,
                    )
                except ValueError as exc:
                    notes.append(f"odds_stopped:{exc}")
                    break
                if isinstance(payload, dict):
                    odds.append(payload)
    return {
        "slate_date": slate.isoformat(),
        "sport": sport_key,
        "bookmakers": HARDROCK_BOOKS,
        "events": daytime,
        "odds": odds,
        "markets_requested": requested,
        "markets_skipped": skipped,
        "markets_returned": markets_with_outcomes(odds),
        "credits": {key: credit_headers.get(key, "") for key in CREDIT_HEADERS},
        "notes": notes,
    }
