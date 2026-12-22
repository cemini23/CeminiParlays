from __future__ import annotations

import csv
from dataclasses import dataclass, replace
from pathlib import Path

from ceminiparlays.closings import MORE_SIDES
from ceminiparlays.markets import canonical_stat
from ceminiparlays.names import resolve_player_key

# Hard outs: never priced, always listed as a scratch.
# practice-squad is a roster status. It is a hard out, not a soft fade.
OUT_STATUSES = {
    "out",
    "ir",
    "inactive",
    "doubtful",
    "nfi",
    "pup",
    "suspended",
    "practice-squad",
    "practice squad",
}
# Active but flagged: keep the leg, warn the operator, never haircut p silently.
FLAG_STATUSES = {"q", "questionable", "gtd", "game-time", "limited", "dnp"}


@dataclass
class LineRow:
    slate_id: str
    platform: str
    player_name: str
    player_key: str
    team: str
    opponent: str
    stat_type: str
    line: float
    side: str
    line_type: str
    captured_at: str
    displayed_multiplier: float | None
    injury_status: str
    book_over: int | None
    book_under: int | None
    book_line: float | None = None
    leg_odds: int | None = None
    slip_odds: int | None = None
    ticket_id: str = ""
    fair_p: float | None = None
    contract_price: float | None = None
    #: Independent (sharp / other-book) fair inputs. They ride on the bet row so
    #: a reference book survives the platform filter in ``rank`` / ``compose``.
    ref_p: float | None = None
    ref_book_over: int | None = None
    ref_book_under: int | None = None
    #: ISO-8601 kickoff time for the leg's game, from The Odds API.
    commence_time: str = ""


@dataclass
class GameRow:
    slate_id: str
    kick: str
    away: str
    home: str
    away_itt: float | None
    home_itt: float | None
    spread_home: float | None
    total: float | None
    roof: str

    @property
    def game_id(self) -> str:
        return f"{self.away}@{self.home}"


@dataclass
class DistRow:
    player_key: str
    player_name: str
    stat_type: str
    median: float
    sigma: float
    family: str
    #: Regular-season games behind the median and sigma. Zero means the file
    #: did not carry a ``games`` column; shrinkage then leaves the model alone.
    games: int = 0


def _optional_int(value: str) -> int | None:
    text = (value or "").strip()
    if not text:
        return None
    return int(text)


def _optional_float(value: str) -> float | None:
    text = (value or "").strip()
    if not text:
        return None
    return float(text)


def _line_value(value: str | None) -> float:
    """Read a prop line. Blank / non-numeric values become ``nan``.

    ``evaluate_legs`` turns ``nan`` into a named ``no-line`` drop, so a fill-in
    slate fails closed instead of aborting the whole CSV read.
    """

    text = (value or "").strip()
    if not text:
        return float("nan")
    try:
        return float(text)
    except ValueError:
        return float("nan")


def read_manual_lines(
    path: Path,
    overrides: dict[str, str] | None = None,
    strict: bool = False,
    invalid: list[tuple[LineRow, str]] | None = None,
) -> list[LineRow]:
    """Read operator-typed lines.

    Rows missing ``team`` or ``opp`` are collected in ``invalid`` as ``no-team``.
    With ``strict=True`` the read aborts: a blank team would otherwise let two
    unknown teams look like a legal two-team slip (I-04).
    """

    rows: list[LineRow] = []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {"player_name", "stat_type", "side"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path} missing columns: {sorted(missing)}")
        for index, raw in enumerate(reader, start=2):
            name = raw["player_name"]
            row = LineRow(
                slate_id=raw.get("slate_id", ""),
                platform=raw.get("platform", "underdog"),
                player_name=name,
                player_key=resolve_player_key(name, overrides, raw.get("player_key")),
                team=raw.get("team", "").upper(),
                opponent=raw.get("opp", raw.get("opponent", "")).upper(),
                stat_type=canonical_stat(raw["stat_type"]),
                line=_line_value(raw.get("line")),
                side=raw["side"].strip().lower(),
                line_type=raw.get("line_type", "standard") or "standard",
                captured_at=raw.get("captured_at", ""),
                displayed_multiplier=_optional_float(raw.get("slip_multiplier", "")),
                injury_status=(raw.get("injury_status") or "").strip().lower(),
                book_over=_optional_int(raw.get("book_over", "")),
                book_under=_optional_int(raw.get("book_under", "")),
                book_line=_optional_float(raw.get("book_line", "")),
                leg_odds=_optional_int(raw.get("leg_odds", "")),
                slip_odds=_optional_int(raw.get("slip_odds", "")),
                ticket_id=(raw.get("ticket_id") or "").strip(),
                fair_p=_optional_float(raw.get("fair_p", "")),
                contract_price=_optional_float(raw.get("contract_price", "")),
                ref_p=_optional_float(raw.get("ref_p", "")),
                ref_book_over=_optional_int(raw.get("ref_book_over", "")),
                ref_book_under=_optional_int(raw.get("ref_book_under", "")),
                commence_time=(raw.get("commence_time") or "").strip(),
            )
            if not row.team or not row.opponent:
                if invalid is not None:
                    invalid.append((row, "no-team"))
                if strict:
                    raise ValueError(
                        f"{path} row {index}: {name} needs both team and opp "
                        "in strict mode"
                    )
            rows.append(row)
    return rows


def expand_two_way_sides(rows: list[LineRow]) -> list[LineRow]:
    """Add the under row when a fetch row stores both book prices.

    Fetch writes one row per point and sets ``side`` to ``more``. Compose
    prices the side on that row. A second row with ``side`` ``less`` lets the
    under use ``book_under``. A one-sided price stays one row.
    """

    seen = {
        (row.player_key, row.team, row.stat_type, row.line, row.side) for row in rows
    }
    expanded = list(rows)
    for row in rows:
        if row.side not in MORE_SIDES:
            continue
        if row.book_over is None or row.book_under is None:
            continue
        key = (row.player_key, row.team, row.stat_type, row.line, "less")
        if key in seen:
            continue
        expanded.append(replace(row, side="less"))
        seen.add(key)
    return expanded


def read_games(path: Path) -> list[GameRow]:
    """Read a slate games file (the ``slate`` input)."""

    games: list[GameRow] = []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {"away", "home"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path} missing columns: {sorted(missing)}")
        for raw in reader:
            games.append(
                GameRow(
                    slate_id=(raw.get("slate_id") or "").strip(),
                    kick=(raw.get("kick") or "").strip(),
                    away=(raw.get("away") or "").strip().upper(),
                    home=(raw.get("home") or "").strip().upper(),
                    away_itt=_optional_float(raw.get("away_itt", "")),
                    home_itt=_optional_float(raw.get("home_itt", "")),
                    spread_home=_optional_float(raw.get("spread_home", "")),
                    total=_optional_float(raw.get("total", "")),
                    roof=(raw.get("roof") or "").strip().lower(),
                )
            )
    return games



def read_distributions(
    path: Path, overrides: dict[str, str] | None = None
) -> dict[tuple[str, str], DistRow]:
    out: dict[tuple[str, str], DistRow] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for raw in reader:
            name = raw.get("player_name", "")
            key = resolve_player_key(name, overrides, raw.get("player_key"))
            stat = raw["stat_type"].strip()
            out[(key, stat)] = DistRow(
                player_key=key,
                player_name=name,
                stat_type=stat,
                median=float(raw["median"]),
                sigma=float(raw.get("sd", raw.get("sigma", 0.0))),
                family=raw.get("family", ""),
                games=_optional_int(raw.get("games", "")) or 0,
            )
    return out


def is_scratched(status: str) -> bool:
    return (status or "").strip().lower() in OUT_STATUSES


def is_flagged(status: str) -> bool:
    return (status or "").strip().lower() in FLAG_STATUSES


def write_csv(path: Path, rows: list[dict[str, object]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
