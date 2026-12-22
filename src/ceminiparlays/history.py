"""Historical 2026 card loader and ESPN box-score grader.

This module is offline. It reads saved cards and a compact ESPN box-score cache
written by ``scripts/fetch_espn_boxscores.py``. No socket is opened here.
"""

from __future__ import annotations

import csv
import json
import math
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ceminiparlays.markets import canonical_stat, is_banned_quarter_prop
from ceminiparlays.payouts import normalize_platform
from ceminiparlays.names import fold_name, loose_name, strip_trailing_suffix
from ceminiparlays.odds import american_to_implied, devig_two_way
from ceminiparlays.roster import normalize_team

REPO_ROOT = Path(__file__).resolve().parents[2]
CACHE_PATH = REPO_ROOT / "data" / "backtest" / "espn_nfl_2026.json"

CORE_CALIBRATION_MARKETS = (
    "pass_yds",
    "rush_yds",
    "rec_yds",
    "receptions",
    "anytime_td",
)

MORE_SIDES = {"more", "over", "yes", "higher", "o"}
LESS_SIDES = {"less", "under", "no", "lower", "u"}

#: (date, week) for the 2026 NFL Sundays and holiday slates with cards on disk.
CARD_WEEKS = {
    "2026-09-13": 1,
    "2026-09-20": 2,
    "2026-10-04": 4,
    "2026-10-11": 5,
    "2026-10-18": 6,
    "2026-10-25": 7,
    "2026-11-01": 8,
    "2026-11-08": 9,
    "2026-11-15": 10,
    "2026-11-22": 11,
    "2026-11-26": 12,
    "2026-11-29": 12,
    "2026-12-06": 13,
    "2026-12-13": 14,
    "2026-12-20": 15,
}

_MARKET_TOKENS = {
    "player_pass_yds": "pass_yds",
    "player_rush_yds": "rush_yds",
    "player_reception_yds": "rec_yds",
    "player_receptions": "receptions",
    "player_anytime_td": "anytime_td",
    "player_1st_td": "first_td",
    "player_pass_interceptions": "interceptions",
    "player_pass_tds": "pass_tds",
    "player_rush_attempts": "rush_att",
    "player_receptions_q4": "receptions_q4",
    "totals_q3": "total_q3",
    "totals": "total",
    "h2h": "moneyline",
    "spreads": "spread",
}

_MARKDOWN_LEG = re.compile(
    r"^(?P<player>.+?)\s+(?P<market>[a-z][a-z0-9_]*)\s+"
    r"(?P<side>over|under|more|less)\s+(?P<line>-?\d+(?:\.\d+)?)\s*"
    r"\((?P<odds>[+-]?\d+)\)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class BookQuote:
    book: str
    odds_over: int | None
    odds_under: int | None
    line: float
    player: str = ""
    market: str = ""


@dataclass(frozen=True)
class HistoricalLeg:
    week: int
    slate_date: str
    ticket_id: str
    player_name: str
    player_key: str
    team: str
    opp: str
    market: str
    side: str
    line: float | None
    odds: int | None
    model_prob: float | None
    model_prob_source: str
    source: str
    tier: str = ""
    stake: float | None = None
    ticket_model_prob: float | None = None
    ledger_role: str = ""

    @property
    def dedupe_key(self) -> tuple[str, str, str, str, str, str, str]:
        line = "" if self.line is None else f"{float(self.line):g}"
        return (
            self.slate_date,
            self.player_key or loose_name(self.player_name),
            self.market,
            self.side,
            line,
            self.team,
            self.slate_date,
        )

    @property
    def entity_key(self) -> tuple[str, str, str, str]:
        line = "" if self.line is None else f"{float(self.line):g}"
        return (
            self.slate_date,
            self.player_key or loose_name(self.player_name),
            self.market,
            self.side,
            line,
        )


@dataclass
class GradedLeg:
    leg: HistoricalLeg
    result: str
    actual: float | None
    reason: str = ""
    market_prob: float | None = None
    market_prob_source: str = ""
    market_books: int = 0
    market_width_cents: int | None = None
    market_target_on_line: bool = True

    @property
    def outcome(self) -> int | None:
        if self.result == "win":
            return 1
        if self.result == "loss":
            return 0
        return None


@dataclass
class CalibrationBin:
    low: float
    high: float
    n: int = 0
    mean_prob: float = 0.0
    hit_rate: float = 0.0
    brier: float = 0.0
    log_loss: float = 0.0
    model_n: int = 0
    market_n: int = 0
    model_brier: float = 0.0
    market_brier: float = 0.0


@dataclass
class CalibrationSummary:
    n_legs: int = 0
    n_graded: int = 0
    n_model: int = 0
    n_market: int = 0
    n_both: int = 0
    hit_rate: float = 0.0
    model_brier: float | None = None
    market_brier: float | None = None
    model_log_loss: float | None = None
    market_log_loss: float | None = None
    model_ece: float | None = None
    market_ece: float | None = None
    bins: list[CalibrationBin] = field(default_factory=list)


def _optional_float(value: object) -> float | None:
    text = str(value or "").strip().replace("+", "").replace("$", "")
    if not text:
        return None
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _optional_int(value: object) -> int | None:
    number = _optional_float(value)
    if number is None:
        return None
    odds = int(round(number))
    if odds == 0 or -100 < odds < 100:
        return None
    return odds


def _canonical_side(value: object) -> str:
    token = str(value or "").strip().lower()
    if token in MORE_SIDES:
        return "over"
    if token in LESS_SIDES:
        return "under"
    return token


def _canonical_market(value: object) -> str:
    token = str(value or "").strip().lower()
    if token in _MARKET_TOKENS:
        token = _MARKET_TOKENS[token]
    return canonical_stat(token)


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _row_to_leg(
    row: dict[str, str],
    *,
    week: int,
    slate_date: str,
    source: str,
) -> HistoricalLeg | None:
    market = _canonical_market(row.get("market") or row.get("stat_type"))
    if not market:
        return None
    player_name = (
        row.get("player_name")
        or row.get("player")
        or row.get("player_or_team")
        or ""
    ).strip()
    if not player_name:
        return None
    team = normalize_team(row.get("team") or "")
    opp = normalize_team(row.get("opp") or row.get("opponent") or "")
    if (not team or not opp) and row.get("game_id"):
        match = re.search(r"([A-Z]{2,3})@([A-Z]{2,3})", str(row.get("game_id") or ""))
        if match:
            team = team or normalize_team(match.group(1))
            opp = opp or normalize_team(match.group(2))
    line = _optional_float(row.get("line") or row.get("reference_line") or row.get("target_line"))
    side = _canonical_side(row.get("side"))
    odds = _optional_int(
        row.get("book_american_odds")
        or row.get("leg_odds")
        or row.get("displayed_odds")
    )
    allow_fair_p = not (
        source.startswith("examples/2026-w01") or source.startswith("runs/")
    )
    model = _optional_float(
        row.get("model_prob")
        or row.get("leg_model_prob")
        or row.get("model_fair_prob")
        or (row.get("fair_p") if allow_fair_p else "")
    )
    model_source = ""
    if model is not None:
        model_source = "model_prob"
    packet_poisson = _optional_float(row.get("packet_poisson_p"))
    if model is None and packet_poisson is not None:
        model = packet_poisson
        model_source = "packet_poisson_p"
    player_key = row.get("player_key") or fold_name(player_name)
    ticket_id = (row.get("ticket_id") or "").strip()
    return HistoricalLeg(
        week=week,
        slate_date=slate_date,
        ticket_id=ticket_id,
        player_name=player_name,
        player_key=player_key,
        team=team,
        opp=opp,
        market=market,
        side=side,
        line=line,
        odds=odds,
        model_prob=model,
        model_prob_source=model_source,
        source=source,
        tier=str(row.get("tier") or ""),
        stake=_optional_float(row.get("ticket_stake_usd") or row.get("stake_usd")),
        ledger_role=str(row.get("ledger_role") or ""),
    )


def _blank_ticket_model_probs(legs: list[HistoricalLeg]) -> list[HistoricalLeg]:
    """Move a repeated per-ticket joint ``model_prob`` off the leg marginals.

    Older cards stored the ticket joint in every row of a multi-leg ticket.
    Equal non-blank cells inside one ticket are a joint, not two marginals.
    """

    groups: dict[tuple[str, str], list[HistoricalLeg]] = {}
    for leg in legs:
        if leg.model_prob is None:
            continue
        key = (leg.slate_date, leg.ticket_id or leg.source)
        groups.setdefault(key, []).append(leg)
    out: list[HistoricalLeg] = []
    joint_by_key: dict[tuple[str, str], float] = {}
    for key, group in groups.items():
        if len(group) > 1:
            first = group[0].model_prob
            if first is not None and all(
                leg.model_prob is not None and abs(leg.model_prob - first) <= 1e-9
                for leg in group
            ):
                joint_by_key[key] = first
    for leg in legs:
        key = (leg.slate_date, leg.ticket_id or leg.source)
        joint = joint_by_key.get(key)
        if joint is not None and leg.model_prob is not None and abs(leg.model_prob - joint) <= 1e-9:
            out.append(
                replace(
                    leg,
                    model_prob=None,
                    model_prob_source="ticket_joint",
                    ticket_model_prob=joint,
                )
            )
        else:
            out.append(leg)
    return out


def _legs_from_lines_csv(
    path: Path, *, week: int, slate_date: str, source: str
) -> list[HistoricalLeg]:
    legs = [
        leg
        for row in _read_csv(path)
        if (
            leg := _row_to_leg(
                row, week=week, slate_date=slate_date, source=source
            )
        )
        is not None
    ]
    return _blank_ticket_model_probs(legs)


def _parse_markdown_card(
    path: Path, *, week: int, slate_date: str, source: str
) -> list[HistoricalLeg]:
    """Parse the simple markdown card tables used in the early weeks."""

    if not path.is_file():
        return []
    legs: list[HistoricalLeg] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 6 or cells[0] in {"Leg", "Ticket", "Ticket #", "---"}:
            continue
        ticket_id = cells[0] if len(cells) >= 9 else cells[0]
        model_text = cells[5] if len(cells) >= 9 else ""
        try:
            ticket_prob = float(model_text)
        except ValueError:
            ticket_prob = None
        leg_cell = cells[3] if len(cells) >= 9 else ""
        game_cell = cells[2] if len(cells) >= 9 else ""
        game_parts = [part.strip() for part in game_cell.split("/") if part.strip()]
        leg_parts = [part.strip() for part in leg_cell.split(";") if part.strip()]
        for index, part in enumerate(leg_parts):
            if not part or part.lower().startswith("displayed"):
                continue
            match = _MARKDOWN_LEG.match(part)
            if not match:
                continue
            game_part = (
                game_parts[index]
                if len(game_parts) == len(leg_parts)
                else (game_parts[0] if game_parts else "")
            )
            teams = re.findall(r"\b([A-Z]{2,3})\b", game_part)
            team = normalize_team(teams[0]) if len(teams) >= 2 else ""
            opp = normalize_team(teams[1]) if len(teams) >= 2 else ""
            player = match.group("player").strip()
            market = _canonical_market(match.group("market"))
            if not market:
                continue
            legs.append(
                HistoricalLeg(
                    week=week,
                    slate_date=slate_date,
                    ticket_id=ticket_id,
                    player_name=player,
                    player_key=fold_name(player),
                    team=team,
                    opp=opp,
                    market=market,
                    side=_canonical_side(match.group("side")),
                    line=float(match.group("line")),
                    odds=_optional_int(match.group("odds")),
                    model_prob=None,
                    model_prob_source="ticket_joint" if ticket_prob else "",
                    source=source,
                    tier=cells[1] if len(cells) >= 9 else "",
                    ticket_model_prob=ticket_prob,
                )
            )
    return legs


def _parse_live_bookmaker_file(path: Path) -> list[tuple[tuple[str, str, str, float], list[BookQuote]]]:
    rows = _read_csv(path)
    if not rows:
        return []
    grouped: dict[tuple[str, str, str, float], dict[str, dict[str, int]]] = {}
    for row in rows:
        book = str(row.get("bookmaker") or row.get("platform") or "").strip().lower()
        if not book:
            continue
        book = {
            "hardrockbet_fl": "hardrock",
            "hardrockbet": "hardrock",
        }.get(book, book)
        player = str(row.get("player") or row.get("player_name") or "").strip()
        market = _canonical_market(row.get("market") or row.get("stat_type"))
        side = _canonical_side(row.get("side"))
        line = _optional_float(row.get("line"))
        if not player or not market or line is None or side not in {"over", "under"}:
            continue
        odds = _optional_int(row.get("american_odds"))
        if odds is None:
            continue
        key = (loose_name(player), market, "", float(line))
        by_book = grouped.setdefault(key, {}).setdefault(book, {})
        by_book[side] = odds
    out: list[tuple[tuple[str, str, str, float], list[BookQuote]]] = []
    for (player, market, _unused, line), books in grouped.items():
        quotes = [
            BookQuote(
                book=book,
                odds_over=odds.get("over"),
                odds_under=odds.get("under"),
                line=line,
                player=player,
                market=market,
            )
            for book, odds in books.items()
            if odds.get("over") is not None and odds.get("under") is not None
        ]
        if quotes:
            out.append(((player, market, "", line), quotes))
    return out


def _parse_lines_multi_book(path: Path) -> list[tuple[tuple[str, str, str, float], list[BookQuote]]]:
    rows = _read_csv(path)
    if not rows or "platform" not in (rows[0] or {}):
        return []
    grouped: dict[tuple[str, str, str, float], dict[str, dict[str, int]]] = {}
    for row in rows:
        book = normalize_platform(str(row.get("platform") or "").strip())
        if not book:
            continue
        player = str(row.get("player_name") or "").strip()
        market = _canonical_market(row.get("stat_type") or row.get("market"))
        line = _optional_float(row.get("line"))
        if not player or not market or line is None:
            continue
        over = _optional_int(row.get("book_over"))
        under = _optional_int(row.get("book_under"))
        if over is None or under is None:
            continue
        key = (loose_name(player), market, "", float(line))
        grouped.setdefault(key, {}).setdefault(book, {"over": over, "under": under})
    out = []
    for (player, market, _unused, line), books in grouped.items():
        quotes = [
            BookQuote(book=book, odds_over=odds["over"], odds_under=odds["under"],
                      line=line, player=player, market=market)
            for book, odds in books.items()
        ]
        if quotes:
            out.append(((player, market, "", line), quotes))
    return out


def _parse_sides_file(path: Path) -> list[tuple[tuple[str, str, str, float], list[BookQuote]]]:
    rows = _read_csv(path)
    if not rows:
        return []
    grouped: dict[tuple[str, str, str, float], dict[str, dict[str, int]]] = {}
    for row in rows:
        player = str(row.get("player_key") or row.get("player_name") or "").strip()
        market = _canonical_market(row.get("stat_type") or row.get("market"))
        line = _optional_float(row.get("line"))
        if not player or not market or line is None:
            continue
        over = _optional_int(row.get("book_over"))
        under = _optional_int(row.get("book_under"))
        if over is None or under is None:
            continue
        key = (player, market, "", float(line))
        grouped.setdefault(key, {}).setdefault("hardrock", {"over": over, "under": under})
    out = []
    for (player, market, _unused, line), books in grouped.items():
        quotes = [
            BookQuote(book=book, odds_over=odds["over"], odds_under=odds["under"],
                      line=line, player=player, market=market)
            for book, odds in books.items()
        ]
        if quotes:
            out.append(((player, market, "", line), quotes))
    return out


def _parse_odds_api_cache(path: Path) -> list[tuple[tuple[str, str, str, float], list[BookQuote]]]:
    if not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    events = raw.get("odds", raw) if isinstance(raw, dict) else raw
    if not isinstance(events, list):
        return []
    grouped: dict[tuple[str, str, str, float], dict[str, dict[str, int]]] = {}
    for event in events:
        for bookmaker in event.get("bookmakers") or []:
            book = str(bookmaker.get("key") or "").strip().lower()
            book = {"hardrockbet_fl": "hardrock", "hardrockbet": "hardrock"}.get(book, book)
            for market in bookmaker.get("markets") or []:
                market_key = _canonical_market(market.get("key"))
                if not market_key:
                    continue
                points: dict[tuple[str, float], dict[str, int]] = {}
                for outcome in market.get("outcomes") or []:
                    name = str(outcome.get("name") or "").strip().lower()
                    player = str(outcome.get("description") or "").strip()
                    point = outcome.get("point")
                    price = _optional_int(outcome.get("price"))
                    if not player or point is None or price is None:
                        continue
                    if name not in {"over", "under"}:
                        continue
                    bucket = points.setdefault((loose_name(player), float(point)), {})
                    bucket[name] = price
                for (player, point), odds in points.items():
                    if "over" not in odds or "under" not in odds:
                        continue
                    key = (player, market_key, "", float(point))
                    grouped.setdefault(key, {}).setdefault(book, odds)
    out = []
    for (player, market, _unused, line), books in grouped.items():
        quotes = [
            BookQuote(book=book, odds_over=odds["over"], odds_under=odds["under"],
                      line=line, player=player, market=market)
            for book, odds in books.items()
        ]
        if quotes:
            out.append(((player, market, "", line), quotes))
    return out


def load_historical_cards(root: Path | None = None) -> list[HistoricalLeg]:
    """Load every 2026 pre-lock card on disk (Weeks 1 to 15)."""

    base = Path(root) if root is not None else REPO_ROOT
    legs: list[HistoricalLeg] = []

    def add(lines: list[HistoricalLeg]) -> None:
        legs.extend(lines)

    # Week 1: the two saved ticket CSVs. Ticket C and ticket 3 are markdown only.
    for name in (
        "examples/2026-w01-sun-ticket-a-rush.csv",
        "examples/2026-w01-sun-ticket-b-atd.csv",
    ):
        add(
            _legs_from_lines_csv(
                base / name,
                week=1,
                slate_date="2026-09-13",
                source=name,
            )
        )
    # Early run cards are local-only (runs/ is not tracked). Load them when present.
    for week, date_text, rel in (
        (2, "2026-09-20", "runs/2026-w02-sun/compose"),
        (4, "2026-10-04", "runs/2026-w04-sun/compose-main"),
        (5, "2026-10-11", "runs/2026-w05-sun/compose"),
    ):
        folder = base / rel
        for path in sorted(folder.glob("ticket-*.csv")):
            add(
                _legs_from_lines_csv(
                    path,
                    week=week,
                    slate_date=date_text,
                    source=str(path.relative_to(base)),
                )
            )
    # Week 6 markdown card.
    add(
        _parse_markdown_card(
            base / "docs/2026-10-18-sunday-hardrock-card.md",
            week=6,
            slate_date="2026-10-18",
            source="docs/2026-10-18-sunday-hardrock-card.md",
        )
    )
    # Week 7 to 15 CSVs.
    csv_cards = [
        (7, "2026-10-25", "data/bets/2026-10-25_hardrock_card.csv"),
        (8, "2026-11-01", "data/bets/2026-11-01_hardrock_card.csv"),
        (10, "2026-11-15", "data/bets/2026-11-15_hardrock_card.csv"),
        (11, "2026-11-22", "config/week11/hardrock_card_2026-11-22.csv"),
        (12, "2026-11-26", "config/week12/hardrock_card_2026-11-26.csv"),
        (12, "2026-11-29", "config/week12/hardrock_card_2026-11-29.csv"),
        (13, "2026-12-06", "config/week13/paper_tickets_2026-12-06.csv"),
        (14, "2026-12-13", "config/week14/hardrock_card_2026-12-13.csv"),
        (15, "2026-12-20", "config/week15/hardrock_card_2026-12-20.csv"),
    ]
    for week, date_text, rel in csv_cards:
        add(
            _legs_from_lines_csv(
                base / rel,
                week=week,
                slate_date=date_text,
                source=rel,
            )
        )
    # Week 9 slate card stores separate leg and slip rows. Keep the slip rows.
    week9_path = base / "parlays-slate/2026-11-08/hardrock_card_2026-11-08.csv"
    rows = _read_csv(week9_path)
    slip_rows = [row for row in rows if row.get("row_type") == "slip"]
    if not slip_rows:
        slip_rows = [row for row in rows if row.get("row_type") == "leg"]
    week9: list[HistoricalLeg] = []
    for row in slip_rows:
        row = dict(row)
        row["player_name"] = row.get("player_or_team") or row.get("player_name") or ""
        row["stat_type"] = row.get("market") or row.get("stat_type") or ""
        row["line"] = row.get("reference_line") or row.get("line") or ""
        row["model_prob"] = row.get("model_fair_prob") or row.get("model_prob") or ""
        leg = _row_to_leg(
            row,
            week=9,
            slate_date="2026-11-08",
            source="parlays-slate/2026-11-08/hardrock_card_2026-11-08.csv",
        )
        if leg is not None:
            week9.append(leg)
    add(_blank_ticket_model_probs(week9))

    # Config week 11 / week 12 cards use market/fair fields; the row reader
    # already maps them. Keep the first occurrence of an exact leg so sync
    # copies and duplicate cards do not double count.
    seen: set[tuple[str, ...]] = set()
    unique: list[HistoricalLeg] = []
    priority = {
        "config/week15/hardrock_card_2026-12-20.csv": 0,
        "config/week14/hardrock_card_2026-12-13.csv": 0,
        "config/week13/paper_tickets_2026-12-06.csv": 0,
        "config/week12/hardrock_card_2026-11-29.csv": 0,
        "config/week12/hardrock_card_2026-11-26.csv": 0,
        "config/week11/hardrock_card_2026-11-22.csv": 0,
        "data/bets/2026-11-15_hardrock_card.csv": 0,
        "data/bets/2026-11-01_hardrock_card.csv": 0,
        "data/bets/2026-10-25_hardrock_card.csv": 0,
        "parlays-slate/2026-11-08/hardrock_card_2026-11-08.csv": 0,
        "docs/2026-10-18-sunday-hardrock-card.md": 0,
    }
    for leg in sorted(legs, key=lambda item: (priority.get(item.source, 1), item.source)):
        key = (*leg.dedupe_key, leg.ticket_id)
        if key in seen:
            continue
        seen.add(key)
        unique.append(leg)
    return unique


def load_market_quotes(
    root: Path | None = None,
) -> dict[tuple[str, str, str, float], list[BookQuote]]:
    """Keyed by ``(slate_date, player_fold, market, line)`` -> book quotes."""

    base = Path(root) if root is not None else REPO_ROOT
    out: dict[tuple[str, str, str, float], list[BookQuote]] = {}

    def add(
        slate_date: str,
        items: list[tuple[tuple[str, str, str, float], list[BookQuote]]],
    ) -> None:
        for (player, market, _unused, line), quotes in items:
            key = (slate_date, fold_name(player), market, float(line))
            out.setdefault(key, quotes)

    add(
        "2026-10-25",
        _parse_odds_api_cache(base / "data/cache/odds_api_nfl_20261025.json"),
    )
    add(
        "2026-11-22",
        _parse_live_bookmaker_file(base / "config/week11/live_lines_2026-11-22.csv"),
    )
    add(
        "2026-11-26",
        _parse_live_bookmaker_file(base / "config/week12/live_lines_2026-11-26.csv"),
    )
    add(
        "2026-11-29",
        _parse_lines_multi_book(base / "config/week12/live_lines_2026-11-29.csv"),
    )
    add(
        "2026-12-13",
        _parse_sides_file(base / "config/week14/hardrock_sides_2026-12-13.csv"),
    )
    add(
        "2026-12-20",
        _parse_sides_file(base / "config/week15/hardrock_sides_2026-12-20.csv"),
    )
    return out


def load_espn_cache(path: Path | None = None) -> dict[str, Any]:
    resolved = Path(path) if path is not None else CACHE_PATH
    if not resolved.is_file():
        return {"games": []}
    return json.loads(resolved.read_text(encoding="utf-8"))


def _surname_matches(name: str, mentioned: set[str]) -> bool:
    parts = loose_name(name).split()
    if not parts:
        return False
    return parts[-1] in mentioned


def _player_lookup(game: dict[str, Any], leg: HistoricalLeg) -> tuple[dict[str, Any] | None, bool]:
    """Find the player in one game. Returns ``(player, mentioned)``."""

    want_name = loose_name(leg.player_name)
    want_team = normalize_team(leg.team)
    matches: list[dict[str, Any]] = []
    for player in (game.get("players") or {}).values():
        if loose_name(str(player.get("name") or "")) == want_name:
            matches.append(player)
    if not matches:
        # Try the stripped suffix spelling (e.g., "Jr." in one source only).
        stripped = loose_name(strip_trailing_suffix(leg.player_name))
        for player in (game.get("players") or {}).values():
            if loose_name(str(player.get("name") or "")) == stripped:
                matches.append(player)
    if want_team and matches:
        team_matches = [
            player for player in matches
            if normalize_team(str(player.get("team") or "")) == want_team
        ]
        if team_matches:
            matches = team_matches
    if matches:
        return matches[0], True
    mentioned = set(game.get("mentioned_surnames") or [])
    return None, _surname_matches(leg.player_name, mentioned)


def _quarter_bucket(player: dict[str, Any], quarter: int) -> dict[str, float]:
    return dict((player.get("q") or {}).get(str(quarter)) or {})


def _player_value(player: dict[str, Any], leg: HistoricalLeg) -> float | None:
    market = leg.market
    quarter_match = re.match(r"^(?P<base>.+)_q(?P<q>[1-4])$", market)
    if quarter_match:
        base = quarter_match.group("base")
        quarter = int(quarter_match.group("q"))
        bucket = _quarter_bucket(player, quarter)
        if base == "receptions":
            return float(bucket.get("receptions", 0.0))
        if base == "rec_yds":
            return float(bucket.get("rec_yds", 0.0))
        if base == "rush_yds":
            return float(bucket.get("rush_yds", 0.0))
        if base == "pass_yds":
            return float(bucket.get("pass_yds", 0.0))
        return None
    if market in {"pass_yds", "rush_yds", "rec_yds", "receptions", "interceptions"}:
        return float(player.get(market, 0.0))
    if market == "anytime_td":
        return float(
            player.get("rush_td", 0.0)
            + player.get("rec_td", 0.0)
            + player.get("return_td", 0.0)
            + player.get("def_td", 0.0)
        )
    return None


def _zero_value(leg: HistoricalLeg) -> float | None:
    if re.match(r"^.+_q[1-4]$", leg.market):
        return 0.0
    if leg.market in {"pass_yds", "rush_yds", "rec_yds", "receptions", "anytime_td", "interceptions"}:
        return 0.0
    return None


def _game_for_leg(games: list[dict[str, Any]], leg: HistoricalLeg) -> dict[str, Any] | None:
    same_week = [game for game in games if int(game.get("week") or 0) == leg.week]
    want = {normalize_team(leg.team), normalize_team(leg.opp)} - {""}
    if want:
        for game in same_week:
            teams = {normalize_team(game.get("home")), normalize_team(game.get("away"))}
            if want <= teams:
                return game
        for game in same_week:
            teams = {normalize_team(game.get("home")), normalize_team(game.get("away"))}
            if want & teams:
                return game
    if len(same_week) == 1:
        return same_week[0]
    return None


def _result_for_side(side: str, line: float | None, actual: float) -> str:
    if line is None:
        line = 0.5 if side == "over" else 0.5
    if actual == line:
        return "push"
    if side == "over":
        return "win" if actual > line else "loss"
    if side == "under":
        return "win" if actual < line else "loss"
    return "ungraded"


def grade_leg(leg: HistoricalLeg, cache: dict[str, Any]) -> tuple[str, float | None, str]:
    """Grade one leg. ``ungraded`` means the box score is not evidence of a 0."""

    market = leg.market
    if market == "first_td":
        return "ungraded", None, "first_td-not-graded"
    game = _game_for_leg(list(cache.get("games") or []), leg)
    if game is None:
        return "ungraded", None, "no-game"
    if market == "total_q3":
        points = game.get("quarter_points") or {}
        total = 0.0
        for team in {normalize_team(leg.team), normalize_team(leg.opp)} - {""}:
            bucket = points.get(team) or {}
            total += sum(float(bucket.get(q) or 0.0) for q in ("1", "2", "3"))
        return _result_for_side(leg.side, leg.line, total), total, "total_q3"
    player, mentioned = _player_lookup(game, leg)
    if player is None:
        if mentioned or "played" in str(game.get("mentioned_surnames")):
            value = _zero_value(leg)
            if value is not None:
                return _result_for_side(leg.side, leg.line, value), value, "pbp-mentioned-zero"
        return "ungraded", None, "not-in-box-score"
    value = _player_value(player, leg)
    if value is None:
        return "ungraded", None, "market-not-supported"
    return _result_for_side(leg.side, leg.line, value), value, ""


def _devig_side_probability(
    quotes: list[BookQuote], *, side: str, target_book: str = "hardrock"
) -> tuple[float | None, int, int | None]:
    """Average power de-vig across non-target books, else the target book.

    Returns ``(side_prob, n_books, max_width_cents)``. The Phase 1 audit uses
    this simple power de-vig. Phase 2 replaces it with the multi-method engine.
    """

    def usable(quote: BookQuote) -> bool:
        return quote.odds_over is not None and quote.odds_under is not None

    non_target = [
        quote for quote in quotes
        if quote.book != target_book and usable(quote)
    ]
    chosen = non_target or [quote for quote in quotes if usable(quote)]
    if not chosen:
        return None, 0, None
    values: list[float] = []
    widths: list[int] = []
    for quote in chosen:
        try:
            result = devig_two_way(int(quote.odds_over), int(quote.odds_under), method="power")
        except ValueError:
            continue
        values.append(result.p_over if side == "over" else result.p_under)
        widths.append(result.market_width_cents)
    if not values:
        return None, 0, None
    return sum(values) / len(values), len(values), max(widths) if widths else None


def attach_market_probabilities(
    legs: list[HistoricalLeg],
    quotes: dict[tuple[str, str, str, float], list[BookQuote]],
) -> list[GradedLeg]:
    graded: list[GradedLeg] = []
    for leg in legs:
        line = float(leg.line) if leg.line is not None else 0.0
        key = (leg.slate_date, fold_name(leg.player_name), leg.market, line)
        book_quotes = quotes.get(key)
        market_prob = None
        market_source = ""
        n_books = 0
        width = None
        target_on_line = False
        if book_quotes:
            p, n_books, width = _devig_side_probability(book_quotes, side=leg.side)
            if p is not None:
                market_prob = p
                market_source = "multi_book_power_devig" if n_books > 1 else "book_power_devig"
            target_on_line = any(
                str(quote.book or "").lower() == "hardrock"
                and quote.odds_over is not None
                and quote.odds_under is not None
                for quote in book_quotes
            )
        elif leg.odds is not None:
            # A one-way card price is not a two-way no-vig probability. Leave blank.
            market_source = "no_two_way"
        graded.append(
            GradedLeg(
                leg=leg,
                result="pending",
                actual=None,
                market_prob=market_prob,
                market_prob_source=market_source,
                market_books=n_books,
                market_width_cents=width,
                market_target_on_line=target_on_line,
            )
        )
    return graded


def grade_historical_legs(
    legs: list[HistoricalLeg],
    *,
    cache: dict[str, Any] | None = None,
    quotes: dict[tuple[str, str, str, float], list[BookQuote]] | None = None,
) -> list[GradedLeg]:
    loaded = cache if cache is not None else load_espn_cache()
    quote_db = quotes if quotes is not None else load_market_quotes()
    graded = attach_market_probabilities(legs, quote_db)
    out: list[GradedLeg] = []
    for item in graded:
        result, actual, reason = grade_leg(item.leg, loaded)
        out.append(
            replace(
                item,
                result=result,
                actual=actual,
                reason=reason,
            )
        )
    return out


def unique_graded_legs(graded: list[GradedLeg]) -> list[GradedLeg]:
    """Deduplicate by leg entity, preferring a row with a model probability."""

    best: dict[tuple[str, str, str, str], GradedLeg] = {}
    order: list[tuple[str, str, str, str]] = []
    for item in graded:
        key = (
            item.leg.slate_date,
            fold_name(item.leg.player_name),
            item.leg.market,
            item.leg.side + ":" + ("" if item.leg.line is None else f"{item.leg.line:g}"),
        )
        if key not in best:
            best[key] = item
            order.append(key)
            continue
        current = best[key]
        if current.leg.model_prob is None and item.leg.model_prob is not None:
            best[key] = item
        elif current.result == "ungraded" and item.result != "ungraded":
            best[key] = item
    return [best[key] for key in order]


def brier_score(prob: float, outcome: float) -> float:
    return (float(prob) - float(outcome)) ** 2


def log_loss(prob: float, outcome: float, *, eps: float = 1e-6) -> float:
    p = min(max(float(prob), eps), 1.0 - eps)
    y = float(outcome)
    return -(y * math.log(p) + (1.0 - y) * math.log(1.0 - p))


DEFAULT_BINS: tuple[tuple[float, float], ...] = (
    (0.0, 0.45),
    (0.45, 0.50),
    (0.50, 0.55),
    (0.55, 0.60),
    (0.60, 0.65),
    (0.65, 1.0001),
)


def _bin_for(prob: float, bins: tuple[tuple[float, float], ...]) -> tuple[float, float]:
    for low, high in bins:
        if low <= prob < high:
            return low, high
    return bins[-1]


def calibration_bins(
    rows: list[tuple[float, float]],
    *,
    bins: tuple[tuple[float, float], ...] = DEFAULT_BINS,
) -> list[CalibrationBin]:
    """Reliability bins with Brier and log loss for paired (prob, outcome)."""

    out = []
    for low, high in bins:
        selected = [
            (p, y) for p, y in rows
            if low <= p < high or (high >= 1.0 and p == 1.0)
        ]
        if not selected:
            out.append(CalibrationBin(low=low, high=high))
            continue
        n = len(selected)
        mean_p = sum(p for p, _ in selected) / n
        hit = sum(y for _, y in selected) / n
        brier = sum(brier_score(p, y) for p, y in selected) / n
        loss = sum(log_loss(p, y) for p, y in selected) / n
        out.append(
            CalibrationBin(
                low=low,
                high=high,
                n=n,
                mean_prob=mean_p,
                hit_rate=hit,
                brier=brier,
                log_loss=loss,
                model_n=n,
                model_brier=brier,
            )
        )
    return out


def expected_calibration_error(
    rows: list[tuple[float, float]],
    *,
    bins: tuple[tuple[float, float], ...] = DEFAULT_BINS,
) -> float | None:
    if not rows:
        return None
    total = len(rows)
    error = 0.0
    for bucket in calibration_bins(rows, bins=bins):
        if bucket.n == 0:
            continue
        error += (bucket.n / total) * abs(bucket.mean_prob - bucket.hit_rate)
    return error


def summarize_calibration(
    graded: list[GradedLeg],
    *,
    unique: bool = True,
) -> CalibrationSummary:
    items = unique_graded_legs(graded) if unique else list(graded)
    settled = [item for item in items if item.outcome is not None]
    model_rows = [
        (float(item.leg.model_prob), float(item.outcome))
        for item in settled
        if item.leg.model_prob is not None
    ]
    market_rows = [
        (float(item.market_prob), float(item.outcome))
        for item in settled
        if item.market_prob is not None
    ]
    both_rows = [
        item for item in settled
        if item.leg.model_prob is not None and item.market_prob is not None
    ]
    model_summary = CalibrationSummary(
        n_legs=len(items),
        n_graded=len(settled),
        n_model=len(model_rows),
        n_market=len(market_rows),
        n_both=len(both_rows),
        hit_rate=(
            sum(float(item.outcome) for item in settled if item.outcome is not None)
            / len(settled)
            if settled
            else 0.0
        ),
        model_brier=(
            sum(brier_score(p, y) for p, y in model_rows) / len(model_rows)
            if model_rows else None
        ),
        market_brier=(
            sum(brier_score(p, y) for p, y in market_rows) / len(market_rows)
            if market_rows else None
        ),
        model_log_loss=(
            sum(log_loss(p, y) for p, y in model_rows) / len(model_rows)
            if model_rows else None
        ),
        market_log_loss=(
            sum(log_loss(p, y) for p, y in market_rows) / len(market_rows)
            if market_rows else None
        ),
        model_ece=expected_calibration_error(model_rows),
        market_ece=expected_calibration_error(market_rows),
        bins=calibration_bins(model_rows),
    )
    return model_summary


def market_group(market: str) -> str:
    if market in CORE_CALIBRATION_MARKETS:
        return market
    if is_banned_quarter_prop(market):
        return "quarter_legacy"
    return "other"


def summarize_by_market(
    graded: list[GradedLeg],
) -> dict[str, CalibrationSummary]:
    unique_items = unique_graded_legs(graded)
    groups: dict[str, list[GradedLeg]] = {}
    for item in unique_items:
        groups.setdefault(market_group(item.leg.market), []).append(item)
    return {
        name: summarize_calibration(items, unique=False)
        for name, items in sorted(groups.items())
    }


def market_probability_from_price(odds: int) -> float:
    """Raw vig-inclusive implied probability of one side, for display only."""

    return american_to_implied(odds)
