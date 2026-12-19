"""HTTP client for the public ESPN slate and the NWS hourly forecast.

Book sites are out of scope. ``urllib.request`` stays in this module.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ceminiparlays.slate_inputs import (
    DAY_CUTOFF_HOUR,
    ESPN_INJURIES,
    STADIUMS,
    Desk,
    build_desk,
    depth_url,
    desk_is_present,
    nws_points_url,
    parse_scoreboard,
    roof_plan,
    roster_url,
    scoreboard_url,
    write_desk,
)

ET = ZoneInfo("America/New_York")
ESPN_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}
NWS_HEADERS = {
    "User-Agent": "CeminiParlays/slate-fetch (github.com/cemini23/CeminiParlays)",
    "Accept": "application/geo+json, application/json",
}


def fetch_json(url: str, *, headers: dict[str, str], timeout: float = 45.0) -> dict:
    """GET one HTTPS JSON object. A non-object body or an HTTP error raises."""

    if not url.startswith("https://"):
        raise ValueError(f"refusing non-HTTPS URL: {url}")
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:180]
        raise ValueError(f"HTTP {exc.code} for {url}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"request failed for {url}: {exc.reason}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"JSON object required: {url}")
    return payload


def _map_json(pairs: list[tuple[str, str]], headers: dict[str, str]) -> dict[str, dict]:
    found: dict[str, dict] = {}
    if not pairs:
        return found
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {
            pool.submit(fetch_json, url, headers=headers): key for key, url in pairs
        }
        for future in as_completed(futures):
            found[futures[future]] = future.result()
    return found


def _hourly_for_home(home: str) -> tuple[dict | None, str]:
    stadium = STADIUMS.get(home)
    plan = roof_plan(home)
    if stadium is None or not plan.fetch_nws:
        return None, plan.note
    lat, lon, _kind = stadium
    points = fetch_json(nws_points_url(lat, lon), headers=NWS_HEADERS)
    hourly_url = str((points.get("properties") or {}).get("forecastHourly") or "")
    if not hourly_url.startswith("https://"):
        return None, f"NO_EVIDENCE no NWS hourly URL for {home}"
    try:
        hourly = fetch_json(hourly_url, headers=NWS_HEADERS)
    except ValueError as exc:
        return None, f"NO_EVIDENCE {exc}"
    return hourly, hourly_url


def fetch_slate_inputs(
    slate: date,
    out_dir: Path,
    *,
    force: bool = False,
    cutoff_hour: int = DAY_CUTOFF_HOUR,
    log=print,
) -> Desk:
    """Fetch the daytime slate and write the desk CSVs when they are not already present."""

    out_dir = Path(out_dir)
    if desk_is_present(out_dir, slate) and not force:
        raise FileExistsError(f"slate inputs present: {out_dir}")
    board_url = scoreboard_url(slate)
    log(f"fetch {board_url}")
    scoreboard = fetch_json(board_url, headers=ESPN_HEADERS)
    log("fetch ESPN depth charts and rosters for each daytime team")
    games, _excluded = parse_scoreboard(scoreboard, slate, cutoff_hour=cutoff_hour)
    if not games:
        raise ValueError(f"scoreboard has no daytime games for {slate.isoformat()}")
    team_ids = sorted({game.away_id for game in games} | {game.home_id for game in games})
    team_ids = [team_id for team_id in team_ids if team_id]
    depth = _map_json([(team_id, depth_url(team_id)) for team_id in team_ids], ESPN_HEADERS)
    roster = _map_json([(team_id, roster_url(team_id)) for team_id in team_ids], ESPN_HEADERS)
    log(f"fetch {ESPN_INJURIES}")
    injuries = fetch_json(ESPN_INJURIES, headers=ESPN_HEADERS)
    hourly: dict[str, dict | None] = {}
    sources: dict[str, str] = {}
    homes = sorted({game.home for game in games})
    for home in homes:
        if not roof_plan(home).fetch_nws:
            hourly[home] = None
            sources[home] = roof_plan(home).note
            continue
        log(f"fetch NWS hourly for {home}")
        payload, source = _hourly_for_home(home)
        hourly[home] = payload
        sources[home] = source
    retrieved = datetime.now(ET).strftime("%Y-%m-%d %I:%M %p ET").replace(" 0", " ")
    desk = build_desk(
        slate=slate,
        scoreboard=scoreboard,
        depth_by_team_id=depth,
        roster_by_team_id=roster,
        injuries=injuries,
        hourly_by_home=hourly,
        nws_source_by_home=sources,
        retrieved=retrieved,
        cutoff_hour=cutoff_hour,
    )
    write_desk(out_dir, desk, source_url=board_url, retrieved=retrieved)
    log(f"wrote {out_dir}")
    return desk
