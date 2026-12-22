"""Fetch and cache compact ESPN NFL box scores for the 2026 season.

This is a local research script. It reads the public ESPN site/core API and
writes ``data/backtest/espn_nfl_2026.json``. The library code never opens a
socket; only this script does.
"""

from __future__ import annotations

import argparse
import json
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ceminiparlays.roster import normalize_team

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "data" / "backtest" / "espn_nfl_2026.json"
SCOREBOARD = (
    "https://site.api.espn.com/apis/site/v2/sports/football/nfl/"
    "scoreboard?year=2026&seasontype=2&week={week}"
)
SUMMARY = (
    "https://site.api.espn.com/apis/site/v2/sports/football/nfl/"
    "summary?event={event_id}"
)
PLAYS = (
    "https://sports.core.api.espn.com/v2/sports/football/leagues/nfl/"
    "events/{event_id}/competitions/{event_id}/plays?limit=1000"
)
_ATHLETE_ID = re.compile(r"/athletes/(\d+)")
_SHORT_NAME = re.compile(r"\b[A-Z][a-zA-Z'-]*\.\s*([A-Z][A-Za-z'-]+)")


def _get(url: str, *, retries: int = 3) -> Any:
    headers = {"User-Agent": "ceminiparlays-research/1.0"}
    last: Exception | None = None
    for attempt in range(retries):
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"ESPN request failed: {url}") from last


def _float(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number != number:
        return 0.0
    return number


def _stat_map(stat: dict[str, Any]) -> dict[str, dict[str, Any]]:
    labels = list(stat.get("labels") or [])
    out: dict[str, dict[str, Any]] = {}
    for athlete in stat.get("athletes") or []:
        info = athlete.get("athlete") or {}
        athlete_id = str(info.get("id") or "")
        name = str(info.get("displayName") or "")
        if not athlete_id or not name:
            continue
        values = dict(zip(labels, athlete.get("stats") or [], strict=False))
        out[athlete_id] = {"name": name, "values": values, "position": info.get("position", "")}
    return out


def _plays_for_game(event_id: str) -> list[dict[str, Any]]:
    payload = _get(PLAYS.format(event_id=event_id))
    return list(payload.get("items") or [])


def _period_quarters(summary: dict[str, Any]) -> tuple[dict[str, dict[str, float]], dict[str, Any]]:
    """Per-team quarter points and first touchdown from scoring plays."""

    points: dict[str, dict[str, float]] = {}
    first_td: dict[str, Any] = {}
    for play in summary.get("scoringPlays") or []:
        team = play.get("team") or {}
        abbr = normalize_team(str(team.get("abbreviation") or ""))
        if not abbr:
            continue
        period = int((play.get("period") or {}).get("number") or 0)
        score_value = _float(play.get("scoreValue"))
        pat = play.get("pointAfterAttempt") or {}
        pat_value = _float(pat.get("value"))
        if score_value <= 0:
            continue
        bucket = points.setdefault(abbr, {})
        bucket[str(period)] = bucket.get(str(period), 0.0) + score_value + max(pat_value, 0.0)
        if not first_td and score_value >= 6:
            first_td = {
                "team": abbr,
                "period": period,
                "text": str(play.get("text") or ""),
            }
    return points, first_td


def _game_payload(week: int, event: dict[str, Any], *, with_plays: bool) -> dict[str, Any]:
    event_id = str(event.get("id"))
    summary = _get(SUMMARY.format(event_id=event_id))
    players: dict[str, dict[str, Any]] = {}
    for team_block in (summary.get("boxscore") or {}).get("players") or []:
        team = team_block.get("team") or {}
        abbr = normalize_team(str(team.get("abbreviation") or ""))
        stats_by_name = {
            str(stat.get("name") or ""): stat
            for stat in team_block.get("statistics") or []
        }
        for stat_name, stat in stats_by_name.items():
            for athlete_id, record in _stat_map(stat).items():
                entry = players.setdefault(
                    athlete_id,
                    {
                        "name": record["name"],
                        "team": abbr,
                        "position": str(
                            record.get("position") or ""
                        ),
                        "pass_yds": 0.0,
                        "pass_tds": 0.0,
                        "interceptions": 0.0,
                        "rush_yds": 0.0,
                        "rush_td": 0.0,
                        "rec_yds": 0.0,
                        "receptions": 0.0,
                        "rec_td": 0.0,
                        "return_td": 0.0,
                        "def_td": 0.0,
                        "q": {},
                    },
                )
                entry["team"] = entry.get("team") or abbr
                values = record["values"]
                if stat_name == "passing":
                    entry["pass_yds"] = _float(values.get("YDS"))
                    entry["pass_tds"] = _float(values.get("TD"))
                    entry["interceptions"] = _float(values.get("INT"))
                elif stat_name == "rushing":
                    entry["rush_yds"] = _float(values.get("YDS"))
                    entry["rush_td"] = _float(values.get("TD"))
                elif stat_name == "receiving":
                    entry["rec_yds"] = _float(values.get("YDS"))
                    entry["receptions"] = _float(values.get("REC"))
                    entry["rec_td"] = _float(values.get("TD"))
                elif stat_name in {"kickReturns", "puntReturns"}:
                    entry["return_td"] = entry.get("return_td", 0.0) + _float(values.get("TD"))
                elif stat_name == "defensive":
                    entry["def_td"] = entry.get("def_td", 0.0) + _float(values.get("TD"))

    points, first_td = _period_quarters(summary)
    mentioned_surnames: set[str] = set()
    plays = _plays_for_game(event_id) if with_plays else []
    if plays:
        for play in plays:
            text = str(play.get("text") or "")
            for match in _SHORT_NAME.finditer(text):
                mentioned_surnames.add(match.group(1).lower())
            period = int((play.get("period") or {}).get("number") or 0)
            if period not in {1, 2, 3, 4}:
                continue
            type_text = str((play.get("type") or {}).get("text") or "")
            yardage = _float(play.get("statYardage"))
            participants = play.get("participants") or []
            by_type: dict[str, list[str]] = {}
            for participant in participants:
                athlete_ref = str(
                    ((participant.get("athlete") or {}).get("$ref") or "")
                )
                found = _ATHLETE_ID.search(athlete_ref)
                if not found:
                    continue
                kind = str(participant.get("type") or "")
                by_type.setdefault(kind, []).append(found.group(1))
            is_rush = type_text in {"Rush", "Rushing Touchdown"}
            is_rec = type_text in {"Pass Reception", "Passing Touchdown", "Receiving Touchdown"}
            is_pass = type_text in {
                "Pass Reception",
                "Passing Touchdown",
                "Receiving Touchdown",
            }
            if is_rush:
                for athlete_id in by_type.get("rusher", []):
                    entry = players.get(athlete_id)
                    if entry is None:
                        continue
                    bucket = entry.setdefault("q", {}).setdefault(str(period), {})
                    bucket["rush_yds"] = bucket.get("rush_yds", 0.0) + yardage
                    if "Touchdown" in type_text:
                        bucket["rush_td"] = bucket.get("rush_td", 0.0) + 1.0
            if is_rec:
                for athlete_id in by_type.get("receiver", []):
                    entry = players.get(athlete_id)
                    if entry is None:
                        continue
                    bucket = entry.setdefault("q", {}).setdefault(str(period), {})
                    bucket["receptions"] = bucket.get("receptions", 0.0) + 1.0
                    bucket["rec_yds"] = bucket.get("rec_yds", 0.0) + yardage
                    if "Touchdown" in type_text:
                        bucket["rec_td"] = bucket.get("rec_td", 0.0) + 1.0
            if is_pass:
                for athlete_id in by_type.get("passer", []):
                    entry = players.get(athlete_id)
                    if entry is None:
                        continue
                    bucket = entry.setdefault("q", {}).setdefault(str(period), {})
                    bucket["pass_yds"] = bucket.get("pass_yds", 0.0) + yardage

    competitions = (summary.get("header") or {}).get("competitions") or []
    competitors = (competitions[0].get("competitors") or []) if competitions else []
    home = away = ""
    for competitor in competitors:
        team = competitor.get("team") or {}
        abbr = normalize_team(str(team.get("abbreviation") or ""))
        if competitor.get("homeAway") == "home":
            home = abbr
        else:
            away = abbr
    status = (
        ((summary.get("header") or {}).get("competitions") or [{}])[0]
        .get("status", {})
        .get("type", {})
        .get("name", "")
    )
    return {
        "event_id": event_id,
        "week": week,
        "date": str(event.get("date") or "")[:10],
        "name": str(event.get("name") or ""),
        "home": home,
        "away": away,
        "status": status,
        "players": players,
        "quarter_points": points,
        "first_td": first_td,
        "mentioned_surnames": sorted(mentioned_surnames),
    }


def fetch_season(weeks: list[int], play_weeks: set[int]) -> dict[str, Any]:
    games: list[dict[str, Any]] = []
    for week in weeks:
        scoreboard = _get(SCOREBOARD.format(week=week))
        events = list(scoreboard.get("events") or [])
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [
                pool.submit(_game_payload, week, event, with_plays=week in play_weeks)
                for event in events
            ]
            for future in futures:
                games.append(future.result())
                print(f"  week {week}: {future.result()['name']}", flush=True)
    return {
        "season": 2026,
        "source": "ESPN public scoreboard, summary, and core plays endpoints",
        "weeks": weeks,
        "games": sorted(games, key=lambda game: (game["week"], game["date"], game["event_id"])),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--weeks", default="1-15")
    parser.add_argument("--play-weeks", default="6-13")
    args = parser.parse_args(argv)

    def expand(text: str) -> list[int]:
        values: list[int] = []
        for part in text.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                low, high = part.split("-", 1)
                values.extend(range(int(low), int(high) + 1))
            else:
                values.append(int(part))
        return values

    weeks = expand(args.weeks)
    play_weeks = set(expand(args.play_weeks))
    payload = fetch_season(weeks, play_weeks)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")
    size_kb = args.out.stat().st_size / 1024.0
    print(f"wrote {args.out} games={len(payload['games'])} size={size_kb:.0f}KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
