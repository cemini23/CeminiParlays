import io
import json
import urllib.error
from urllib.parse import parse_qs, urlparse

from datetime import date

from ceminiparlays.odds_api import (
    BOOKMAKER_TO_PLATFORM,
    FETCH_BOOKS,
    MARKET_TO_STAT,
    TEAM_NAMES,
    bookmakers_for_platforms,
    daytime_nfl_events,
    et_slate_window,
    event_odds_url,
    events_url,
    get_json,
    markets_for_budget,
    parse_books,
    public_event_odds_url,
    pull_hardrock_daytime,
    redact_url,
    regions_for_platforms,
    resolve_api_key,
    select_bookmakers,
    select_scored_markets,
    team_code,
    utc_day_window,
)


def test_market_and_book_maps() -> None:
    assert MARKET_TO_STAT["player_pass_yds"] == "pass_yds"
    assert MARKET_TO_STAT["player_rush_yds"] == "rush_yds"
    assert MARKET_TO_STAT["player_reception_yds"] == "rec_yds"
    assert MARKET_TO_STAT["player_receptions"] == "receptions"
    assert MARKET_TO_STAT["player_receptions_q4"] == "receptions_q4"
    assert MARKET_TO_STAT["player_pass_interceptions"] == "interceptions"
    assert MARKET_TO_STAT["totals_q3"] == "total_q3"
    assert MARKET_TO_STAT["player_rush_attempts"] == "rush_att"
    assert MARKET_TO_STAT["player_pass_tds"] == "pass_tds"
    assert MARKET_TO_STAT["player_1st_td"] == "first_td"
    assert MARKET_TO_STAT["player_anytime_td"] == "anytime_td"
    assert MARKET_TO_STAT["h2h"] == "moneyline"
    assert MARKET_TO_STAT["spreads"] == "spread"
    assert MARKET_TO_STAT["totals"] == "total"
    assert BOOKMAKER_TO_PLATFORM["fanduel"] == "fanduel"
    assert BOOKMAKER_TO_PLATFORM["draftkings"] == "draftkings"
    assert BOOKMAKER_TO_PLATFORM["betmgm"] == "betmgm"
    assert BOOKMAKER_TO_PLATFORM["hardrockbet"] == "hardrock"
    assert BOOKMAKER_TO_PLATFORM["hardrockbet_fl"] == "hardrock"


def test_team_names_cover_odds_api_full_names() -> None:
    assert TEAM_NAMES["Buffalo Bills"] == "BUF"
    assert TEAM_NAMES["Kansas City Chiefs"] == "KC"
    assert TEAM_NAMES["Los Angeles Rams"] == "LAR"
    assert TEAM_NAMES["Washington Commanders"] == "WAS"
    assert team_code("Chicago Bears") == "CHI"
    assert team_code("carolina panthers") == "CAR"


def test_redact_url_strips_apikey(monkeypatch) -> None:
    monkeypatch.delenv("THE_ODDS_API_KEY", raising=False)
    url = events_url(
        "americanfootball_nfl",
        "2026-09-13T00:00:00Z",
        "2026-09-14T00:00:00Z",
        "dummy-key-value",
    )
    assert "dummy-key-value" in url
    redacted = redact_url(url)
    assert "apiKey" not in redacted
    assert "apikey" not in redacted.lower()
    assert "dummy-key-value" not in redacted
    odds = event_odds_url(
        "americanfootball_nfl",
        "evt-1",
        regions="us,us2",
        markets="player_pass_yds",
        bookmakers="fanduel,hardrockbet_fl",
        api_key="dummy-key-value",
    )
    assert "/events/evt-1/odds" in odds
    parsed = urlparse(odds)
    assert parse_qs(parsed.query)["oddsFormat"] == ["american"]
    assert "apiKey" not in redact_url(odds)


def test_prefer_hardrock_fl() -> None:
    books = [
        {"key": "hardrockbet", "markets": []},
        {"key": "hardrockbet_fl", "markets": []},
        {"key": "fanduel", "markets": []},
    ]
    selected = select_bookmakers(books)
    assert [book["key"] for book in selected] == ["hardrockbet_fl", "fanduel"]
    assert bookmakers_for_platforms(["hardrock"]) == ["hardrockbet", "hardrockbet_fl"]


class _FakeResponse:
    def __init__(self, payload: object, headers: dict[str, str] | None = None) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.headers = headers or {
            "x-requests-remaining": "10",
            "x-requests-used": "2",
        }

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


def test_get_json_uses_injectable_opener() -> None:
    class Opener:
        def open(self, request, timeout=None):
            assert timeout == 30
            assert "apiKey" not in request.full_url
            return _FakeResponse({"ok": True})

    payload, headers = get_json("https://example.test/v4/ok", opener=Opener())
    assert payload == {"ok": True}
    assert headers["x-requests-remaining"] == "10"
    assert headers["x-requests-used"] == "2"


def test_get_json_retries_once_on_http_429() -> None:
    slept: list[float] = []

    class Opener:
        def __init__(self) -> None:
            self.calls = 0

        def open(self, request, timeout=None):
            self.calls += 1
            if self.calls == 1:
                raise urllib.error.HTTPError(
                    request.full_url,
                    429,
                    "Too Many Requests",
                    {},
                    io.BytesIO(b""),
                )
            return _FakeResponse({"id": "evt"})

    opener = Opener()
    payload, headers = get_json(
        "https://example.test/v4/odds",
        opener=opener,
        sleeper=slept.append,
    )
    assert opener.calls == 2
    assert slept == [2]
    assert payload == {"id": "evt"}
    assert headers["x-requests-remaining"] == "10"


def test_et_slate_window_includes_snf_kickoff() -> None:
    kick = "2026-09-14T00:20:00Z"
    start, end = et_slate_window(date(2026, 9, 13))
    assert start <= kick < end
    utc_start, utc_end = utc_day_window(date(2026, 9, 13))
    assert not (utc_start <= kick < utc_end)


def test_resolve_api_key_unset(monkeypatch) -> None:
    monkeypatch.delenv("THE_ODDS_API_KEY", raising=False)
    try:
        resolve_api_key()
    except ValueError as exc:
        assert str(exc) == "THE_ODDS_API_KEY is unset"
    else:
        raise AssertionError("expected unset key to fail")


def test_underdog_and_pinnacle_are_fetchable() -> None:
    assert BOOKMAKER_TO_PLATFORM["underdog"] == "underdog"
    assert BOOKMAKER_TO_PLATFORM["pinnacle"] == "pinnacle"
    assert "underdog" in FETCH_BOOKS
    assert "pinnacle" in FETCH_BOOKS


def test_daytime_filter_drops_night_pairs() -> None:
    events = [
        {
            "id": "day",
            "away_team": "KC",
            "home_team": "CIN",
            "commence_time": "2026-12-13T18:00:00Z",
        },
        {
            "id": "late",
            "away_team": "NYG",
            "home_team": "SEA",
            "commence_time": "2026-12-13T21:25:00Z",
        },
        {
            "id": "snf",
            "away_team": "BUF",
            "home_team": "GB",
            "commence_time": "2026-12-13T18:05:00Z",
        },
        {
            "id": "mnf",
            "away_team": "PIT",
            "home_team": "JAX",
            "commence_time": "2026-12-15T01:15:00Z",
        },
    ]
    kept = daytime_nfl_events(events, date(2026, 12, 13))
    assert [event["id"] for event in kept] == ["day", "late"]


def test_scored_markets_skip_featured_and_missing_quarters() -> None:
    requested, skipped = select_scored_markets(
        ["h2h", "player_pass_yds", "player_receptions_q4", "spreads"]
    )
    assert requested == ["player_pass_yds"]
    assert skipped == ["player_receptions_q4", "totals_q3"]
    assert markets_for_budget(requested, 2, 2) == ["player_pass_yds"]


def test_public_odds_url_has_no_key_and_no_regions() -> None:
    url = public_event_odds_url(
        "americanfootball_nfl",
        "evt-1",
        markets="player_pass_yds",
        bookmakers="hardrockbet_fl,hardrockbet",
    )
    assert "apiKey" not in url
    assert "regions=" not in url
    assert "oddsFormat=american" in url


def test_pull_hardrock_daytime_uses_the_header_and_catalog() -> None:
    secret = "unit-test-odds-key"
    calls: list[str] = []

    class Opener:
        def open(self, request, timeout=None):
            assert "apiKey" not in request.full_url
            assert request.get_header("X-api-key") == secret
            calls.append(request.full_url)
            if "/markets?" in request.full_url:
                body = {
                    "bookmakers": [
                        {
                            "key": "hardrockbet_fl",
                            "markets": [
                                {"key": "player_pass_yds"},
                                {"key": "h2h"},
                                {"key": "player_receptions_q4"},
                            ],
                        },
                        {"key": "hardrockbet", "markets": [{"key": "player_rush_yds"}]},
                    ]
                }
                headers = {
                    "x-requests-remaining": "40",
                    "x-requests-used": "2",
                    "x-requests-last": "1",
                }
            elif "/odds?" in request.full_url:
                body = {
                    "id": "priced",
                    "home_team": "Cincinnati Bengals",
                    "away_team": "Kansas City Chiefs",
                    "bookmakers": [
                        {
                            "key": "hardrockbet_fl",
                            "markets": [
                                {
                                    "key": "player_pass_yds",
                                    "outcomes": [
                                        {
                                            "name": "Over",
                                            "description": "Patrick Mahomes",
                                            "price": -110,
                                            "point": 267.5,
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
                headers = {
                    "x-requests-remaining": "38",
                    "x-requests-used": "4",
                    "x-requests-last": "1",
                }
            else:
                body = [
                    {
                        "id": "day",
                        "away_team": "KC",
                        "home_team": "CIN",
                        "commence_time": "2026-12-13T18:00:00Z",
                    },
                    {
                        "id": "snf",
                        "away_team": "BUF",
                        "home_team": "GB",
                        "commence_time": "2026-12-14T01:20:00Z",
                    },
                ]
                headers = {
                    "x-requests-remaining": "41",
                    "x-requests-used": "1",
                    "x-requests-last": "0",
                }
            return _FakeResponse(body, headers)

    payload = pull_hardrock_daytime(date(2026, 12, 13), secret, opener=Opener())
    assert secret not in json.dumps(payload)
    assert [event["id"] for event in payload["events"]] == ["day"]
    assert payload["markets_requested"] == ["player_pass_yds"]
    assert payload["markets_returned"] == ["player_pass_yds"]
    assert "player_receptions_q4" in payload["markets_skipped"]
    assert "totals_q3" in payload["markets_skipped"]
    assert payload["credits"]["x-requests-remaining"] == "38"
    assert sum("/odds?" in url for url in calls) == 1
    assert sum("/markets?" in url for url in calls) == 1


def test_parse_books_accepts_underdog_pinnacle_and_ud_alias() -> None:
    assert parse_books("hardrock,underdog,pinnacle") == ["hardrock", "underdog", "pinnacle"]
    assert parse_books("ud") == ["underdog"]
    # The default must not change: existing CLI behavior and tests stay put.
    assert parse_books(None) == ["hardrock", "fanduel", "draftkings"]


def test_regions_add_dfs_and_eu_only_when_requested() -> None:
    assert regions_for_platforms("us,us2", parse_books(None)) == "us,us2"
    assert (
        regions_for_platforms("us,us2", parse_books("hardrock,underdog,pinnacle"))
        == "us,us2,us_dfs,eu"
    )
    assert regions_for_platforms("us", ["underdog"]) == "us,us_dfs"
    # An already-present region is not duplicated.
    assert regions_for_platforms("us,eu", ["pinnacle"]) == "us,eu"
