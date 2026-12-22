"""Week 14 live card: calibrated core sleeve plus two lotto tickets.

The builder reads only the cached Hard Rock board under ``config/week14``. It
makes no network call and it never submits a bet. It writes the pre-lock
snapshot, the pending ledger, and the card files.

Tiers:
  * ``core``  - best calibrated 1-, 2-, and 3-leg tickets, $2-$5 each.
  * ``lotto`` - a touchdown slip and a combo slip, $2.00 each.
"""

from __future__ import annotations

import argparse
import csv
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ceminiparlays.card_sync import default_sync_roots, sync_named_files
from ceminiparlays.compose import (
    PRELOCK_CARD_FIELDS,
    TICKET_FIELDS,
    canonical_card_side,
    compose_tickets,
    displayed_leg_odds,
    prelock_record,
    ticket_model_probability,
)
from ceminiparlays.environment import (
    read_environment,
    require_complete_env_odds,
    write_env_status,
)
from ceminiparlays.io import (
    DistRow,
    LineRow,
    read_distributions,
    read_manual_lines,
    write_csv,
)
from ceminiparlays.names import fold_name
from ceminiparlays.odds import american_to_decimal, american_to_implied
from ceminiparlays.slips import (
    STALE_LINE_RATIO,
    STALE_ROLE_WARN,
    STALE_SMALL_SAMPLE_GAMES,
    EvaluatedLeg,
    evaluate_legs,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
WEEK_DIR = REPO_ROOT / "config" / "week14"
SLATE = "2026-12-13"
BANKROLL = 20.0
CORE_BUDGET = 14.0
TD_LOTTO_STAKE = 1.5
COMBO_LOTTO_STAKE = 2.0
CORE_MIN_EDGE = 0.02
CORE_MARKETS = frozenset({"pass_yds", "rush_yds", "rec_yds", "receptions"})
MORE_SIDES = frozenset({"more", "over", "higher", "o"})
SCORING_POSITIONS = frozenset({"RB", "WR", "TE", "FB"})
EXCLUDED_NAMES = ("Jahmyr Gibbs", "D'Andre Swift", "Puka Nacua")

LEDGER_FIELDS = [
    "ticket_id",
    "tier",
    "leg_num",
    "game_id",
    "kick_et",
    "player_name",
    "gsis_id",
    "team",
    "opp",
    "market",
    "side",
    "line",
    "book_american_odds",
    "model_prob",
    "tax_adj_ev",
    "ticket_stake_usd",
    "t90_flag",
    "boost_pct",
    "displayed_boosted_payout",
    "off_card",
    "leg_statuses",
    "leg_model_prob",
    "ticket_status_override",
    "cashout_amount_usd",
    "paper",
    "displayed_odds",
    "implied_prob",
    "leg_status",
    "actual",
    "prop_edge",
    "p_joint",
    "ticket_ev",
]


@dataclass(frozen=True)
class CardLeg:
    player_name: str
    player_key: str
    team: str
    opp: str
    market: str
    side: str
    line: float | None
    odds: int
    model_p: float
    market_p: float | None
    edge: float
    game_id: str = ""
    kick_et: str = ""
    injury_status: str = ""


@dataclass(frozen=True)
class CardTicket:
    ticket_id: str
    tier: str
    legs: tuple[CardLeg, ...]
    stake: float

    @property
    def decimal(self) -> float:
        total = 1.0
        for leg in self.legs:
            total *= american_to_decimal(leg.odds)
        return total

    @property
    def joint_p(self) -> float:
        total = 1.0
        for leg in self.legs:
            total *= leg.model_p
        return total

    @property
    def ev(self) -> float:
        return self.joint_p * self.decimal - 1.0


def _game_map(week_dir: Path) -> dict[str, tuple[str, str]]:
    """Team -> (AWAY@HOME, kick ET) from the cached weather file."""

    path = week_dir / f"weather_{SLATE}.csv"
    out: dict[str, tuple[str, str]] = {}
    if not path.is_file():
        return out
    with path.open(newline="", encoding="utf-8") as handle:
        for raw in csv.DictReader(handle):
            game = (raw.get("game") or "").strip().upper()
            kick = (raw.get("kick") or "").strip()
            for team in game.split("@"):
                if team:
                    out[team] = (game, kick)
    return out


def _game_for(
    team: str, opp: str, games: dict[str, tuple[str, str]]
) -> tuple[str, str]:
    need = {value for value in (team, opp) if value}
    for key in (team, opp):
        entry = games.get(key)
        if entry is None:
            continue
        game, kick = entry
        if not need or need <= set(game.split("@")):
            return game, kick
    return "", ""


def _status_sets(week_dir: Path) -> tuple[set[str], set[str]]:
    scratches: set[str] = set()
    questionable: set[str] = set()
    scratch_path = week_dir / f"scratches_{SLATE}.csv"
    if scratch_path.is_file():
        with scratch_path.open(newline="", encoding="utf-8") as handle:
            for raw in csv.DictReader(handle):
                if raw.get("player"):
                    scratches.add(fold_name(raw["player"]))
    question_path = week_dir / f"questionable_{SLATE}.csv"
    if question_path.is_file():
        with question_path.open(newline="", encoding="utf-8") as handle:
            for raw in csv.DictReader(handle):
                if raw.get("player"):
                    questionable.add(fold_name(raw["player"]))
    return scratches, questionable


def _apply_statuses(
    lines: list[LineRow], scratches: set[str], questionable: set[str]
) -> None:
    hard = scratches | {fold_name(name) for name in EXCLUDED_NAMES}
    for row in lines:
        key = fold_name(row.player_name)
        if key in hard:
            row.injury_status = "out"
        elif key in questionable:
            row.injury_status = "questionable"


def evaluate_board(
    week_dir: Path = WEEK_DIR,
) -> tuple[
    list[LineRow],
    dict[tuple[str, str], DistRow],
    object,
    list[EvaluatedLeg],
    list[EvaluatedLeg],
]:
    lines = read_manual_lines(week_dir / f"hardrock_sides_{SLATE}.csv")
    scratches, questionable = _status_sets(week_dir)
    _apply_statuses(lines, scratches, questionable)
    dists = read_distributions(week_dir / f"distributions_{SLATE}.csv")
    environment = read_environment(week_dir / "environment.csv")
    live, excluded = evaluate_legs(
        lines,
        dists,
        0.0,
        platform="hardrock",
        environment=environment,
    )
    return lines, dists, environment, live, excluded


def core_pool(live: list[EvaluatedLeg]) -> list[EvaluatedLeg]:
    """Calibrated prop legs, one side per player-market-line, best edge first."""

    best: dict[tuple[str, str, float], EvaluatedLeg] = {}
    for leg in live:
        if leg.line.stat_type not in CORE_MARKETS:
            continue
        if leg.model_p is None or leg.prop_edge is None:
            continue
        if leg.prop_edge < CORE_MIN_EDGE:
            continue
        key = (leg.line.player_key, leg.line.stat_type, float(leg.line.line))
        current = best.get(key)
        if current is None or float(leg.prop_edge) > float(current.prop_edge or 0.0):
            best[key] = leg
    return sorted(best.values(), key=lambda leg: -(leg.prop_edge or 0.0))


def _view(leg: EvaluatedLeg, games: dict[str, tuple[str, str]]) -> CardLeg:
    odds = displayed_leg_odds(leg)
    if odds is None:
        odds = leg.line.leg_odds
    if odds is None:
        raise ValueError(f"no displayed price for {leg.line.player_key}")
    game, kick = _game_for(leg.line.team, leg.line.opponent, games)
    return CardLeg(
        player_name=leg.line.player_name,
        player_key=leg.line.player_key,
        team=leg.line.team,
        opp=leg.line.opponent,
        market=leg.line.stat_type,
        side=leg.line.side,
        line=leg.line.line,
        odds=int(odds),
        model_p=float(leg.model_p),
        market_p=leg.market_implied_p,
        edge=float(leg.prop_edge or 0.0),
        game_id=game,
        kick_et=kick,
        injury_status=leg.line.injury_status,
    )


def core_stakes(count: int) -> list[float]:
    """A flat stake per core ticket that deploys most of the $14 sleeve."""

    if count < 1:
        return []
    base = min(5.0, max(2.0, CORE_BUDGET / count))
    stake = round(base * 2.0) / 2.0
    return [stake for _ in range(count)]


def _line_key(leg: EvaluatedLeg) -> tuple[str, str, str, float]:
    return (
        leg.line.player_key,
        leg.line.stat_type,
        leg.line.side,
        float(leg.line.line),
    )


def _compose_size(
    pool: list[EvaluatedLeg],
    environment: object,
    size: int,
    count: int,
) -> list[list[EvaluatedLeg]]:
    if not pool or count < 1:
        return []
    return compose_tickets(
        pool,
        n_tickets=count,
        sizes=[size],
        min_odds=None,
        max_odds=None,
        markets=None,
        environment=environment,  # type: ignore[arg-type]
        max_legs_per_market=2,
        min_edge=CORE_MIN_EDGE,
        max_tickets_per_leg=1,
    )


def build_core(
    pool: list[EvaluatedLeg],
    environment: object,
    games: dict[str, tuple[str, str]],
) -> list[CardTicket]:
    """One single, two doubles, then one triple, in that order.

    ``compose_tickets`` fills the whole card at the first requested size, so
    each size needs its own call. Legs already on the card stay out of later
    calls, which keeps ``max_tickets_per_leg`` at one across the sleeve.
    """

    tickets: list[list[EvaluatedLeg]] = []
    used: set[tuple[str, str, str, float]] = set()
    for size, count in ((1, 1), (2, 2), (3, 1)):
        remaining = [leg for leg in pool if _line_key(leg) not in used]
        for ticket in _compose_size(remaining, environment, size, count):
            tickets.append(ticket)
            used.update(_line_key(leg) for leg in ticket)
    stakes = core_stakes(len(tickets))
    out: list[CardTicket] = []
    for index, (legs, stake) in enumerate(zip(tickets, stakes, strict=True), start=1):
        views = tuple(_view(leg, games) for leg in legs)
        out.append(CardTicket(f"core-{index:03d}", "core", views, stake))
    return out


def _team_lookup(lines: list[LineRow]) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for row in lines:
        if row.team and row.opponent:
            out.setdefault(row.player_key, (row.team, row.opponent))
    return out


def _positions(week_dir: Path) -> dict[str, str]:
    """Folded player name -> position, from the cached roster."""

    path = week_dir / f"roster_{SLATE}.csv"
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    with path.open(newline="", encoding="utf-8") as handle:
        for raw in csv.DictReader(handle):
            name = raw.get("player") or ""
            if name:
                out.setdefault(fold_name(name), (raw.get("pos") or "").upper())
    return out


def build_td_lotto(
    lines: list[LineRow],
    scratches: set[str],
    games: dict[str, tuple[str, str]],
    teams: dict[str, tuple[str, str]],
    positions: dict[str, str],
    n_legs: int = 4,
) -> tuple[CardLeg, ...]:
    """The most likely anytime-TD scorers, one per game.

    The cached ``ref_p`` is the pool de-vig: it is the closest thing to a TD
    model in the file. Ranking by that probability (not by edge) keeps the
    slip on real red-zone players instead of longshot kickers and QBs.
    """

    hard = scratches | {fold_name(name) for name in EXCLUDED_NAMES}
    seen: set[str] = set()
    candidates: list[CardLeg] = []
    for row in lines:
        if row.stat_type != "anytime_td" or row.side not in MORE_SIDES:
            continue
        if row.leg_odds is None or row.ref_p is None:
            continue
        key = fold_name(row.player_name)
        if key in hard or key in seen:
            continue
        if positions and positions.get(key, "") not in SCORING_POSITIONS:
            continue
        team, opp = teams.get(row.player_key, (row.team, row.opponent))
        if not team or not opp:
            continue
        seen.add(key)
        implied = american_to_implied(row.leg_odds)
        game, kick = _game_for(team, opp, games)
        candidates.append(
            CardLeg(
                player_name=row.player_name,
                player_key=row.player_key,
                team=team,
                opp=opp,
                market=row.stat_type,
                side=row.side,
                line=None,
                odds=int(row.leg_odds),
                model_p=float(row.ref_p),
                market_p=implied,
                edge=float(row.ref_p) - implied,
                game_id=game,
                kick_et=kick,
                injury_status=row.injury_status,
            )
        )
    candidates.sort(key=lambda leg: -leg.model_p)
    picked: list[CardLeg] = []
    used: set[frozenset[str]] = set()
    for leg in candidates:
        game_key = frozenset((leg.team, leg.opp))
        if game_key in used:
            continue
        used.add(game_key)
        picked.append(leg)
        if len(picked) >= n_legs:
            break
    return tuple(picked)


def build_combo_lotto(
    pool: list[EvaluatedLeg],
    games: dict[str, tuple[str, str]],
    n_legs: int = 4,
    blocked: set[tuple[str, str, str, float]] | None = None,
) -> tuple[CardLeg, ...]:
    """The strongest calibrated core legs, one per game.

    ``blocked`` is the set of core legs already on the card. A combo does not
    place the same player, market, side, and line on a second ticket.
    """

    used_legs = blocked or set()
    picked: list[CardLeg] = []
    used: set[frozenset[str]] = set()
    for leg in pool:
        if not leg.line.team or not leg.line.opponent:
            continue
        if _line_key(leg) in used_legs:
            continue
        game_key = frozenset((leg.line.team, leg.line.opponent))
        if game_key in used:
            continue
        used.add(game_key)
        picked.append(_view(leg, games))
        if len(picked) >= n_legs:
            break
    return tuple(picked)


def build_card(week_dir: Path = WEEK_DIR) -> dict[str, object]:
    lines, dists, environment, live, excluded = evaluate_board(week_dir)
    games = _game_map(week_dir)
    scratches, _questionable = _status_sets(week_dir)
    pool = core_pool(live)
    core = build_core(pool, environment, games)
    blocked = {
        (leg.player_key, leg.market, leg.side, float(leg.line))
        for ticket in core
        for leg in ticket.legs
        if leg.line is not None
    }
    td = build_td_lotto(
        lines,
        scratches,
        games,
        _team_lookup(lines),
        _positions(week_dir),
    )
    combo = build_combo_lotto(pool, games, blocked=blocked)
    lotto: list[CardTicket] = []
    if td:
        lotto.append(CardTicket("lotto-1", "lotto", td, TD_LOTTO_STAKE))
    if combo:
        lotto.append(CardTicket("lotto-2", "lotto", combo, COMBO_LOTTO_STAKE))
    return {
        "core": core,
        "lotto": lotto,
        "live": live,
        "excluded": excluded,
        "dists": dists,
        "pool": pool,
    }


def ledger_rows(tickets: list[CardTicket]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for ticket in tickets:
        joint = ticket.joint_p
        ev = ticket.ev
        for number, leg in enumerate(ticket.legs, start=1):
            decimal = american_to_decimal(leg.odds)
            rows.append(
                {
                    "ticket_id": ticket.ticket_id,
                    "tier": ticket.tier,
                    "leg_num": number,
                    "game_id": leg.game_id,
                    "kick_et": leg.kick_et,
                    "player_name": leg.player_name,
                    "gsis_id": "",
                    "team": leg.team,
                    "opp": leg.opp,
                    "market": leg.market,
                    "side": leg.side,
                    "line": "" if leg.line is None else leg.line,
                    "book_american_odds": leg.odds,
                    "model_prob": f"{leg.model_p:.6f}",
                    "tax_adj_ev": f"{leg.model_p * decimal - 1.0:.6f}",
                    "ticket_stake_usd": f"{ticket.stake:.2f}",
                    "t90_flag": (
                        "questionable" if leg.injury_status == "questionable" else ""
                    ),
                    "boost_pct": "",
                    "displayed_boosted_payout": "",
                    "off_card": "false",
                    "leg_statuses": "",
                    "leg_model_prob": f"{leg.model_p:.6f}",
                    "ticket_status_override": "",
                    "cashout_amount_usd": "",
                    "paper": "false",
                    "displayed_odds": leg.odds,
                    "implied_prob": f"{american_to_implied(leg.odds):.6f}",
                    "leg_status": "PENDING",
                    "actual": "",
                    "prop_edge": f"{leg.edge:.6f}",
                    "p_joint": f"{joint:.6f}",
                    "ticket_ev": f"{ev:.6f}",
                }
            )
    return rows


def prelock_legs(tickets: list[CardTicket]) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for ticket in tickets:
        for leg in ticket.legs:
            record = prelock_record(
                displayed_odds=leg.odds,
                model_prob=leg.model_p,
                market=leg.market,
                side=leg.side,
                line="" if leg.line is None else leg.line,
                paper=False,
                entity=leg.player_key or leg.player_name,
            )
            record["tier"] = ticket.tier
            record["ticket_id"] = ticket.ticket_id
            out.append(record)
    return out


def prelock_card_rows(tickets: list[CardTicket]) -> list[dict[str, object]]:
    """Canonical Hard Rock card rows with the ticket-level joint model P."""

    rows: list[dict[str, object]] = []
    for ticket in tickets:
        joint = ticket_model_probability([leg.model_p for leg in ticket.legs])
        joint_cell = "" if joint is None else f"{joint:.6f}"
        for leg in ticket.legs:
            rows.append(
                {
                    "ticket_id": ticket.ticket_id,
                    "slate_id": SLATE,
                    "platform": "hardrock",
                    "player_name": leg.player_name,
                    "player_key": leg.player_key,
                    "team": leg.team,
                    "opp": leg.opp,
                    "market": leg.market,
                    "line": "" if leg.line is None else leg.line,
                    "side": canonical_card_side(leg.side),
                    "book_over": "",
                    "book_under": "",
                    "leg_odds": leg.odds,
                    "slip_odds": "",
                    "slip_multiplier": "",
                    "contract_price": "",
                    "fair_p": f"{leg.model_p:.6f}",
                    "injury_status": leg.injury_status,
                    "displayed_odds": leg.odds,
                    "model_prob": f"{leg.model_p:.6f}",
                    "ticket_model_prob": joint_cell,
                    "tier": ticket.tier,
                    "paper": "false",
                }
            )
    return rows


def card_rows(tickets: list[CardTicket]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for ticket in tickets:
        for leg in ticket.legs:
            rows.append(
                {
                    "ticket_id": ticket.ticket_id,
                    "slate_id": SLATE,
                    "platform": "hardrock",
                    "player_name": leg.player_name,
                    "player_key": leg.player_key,
                    "team": leg.team,
                    "opp": leg.opp,
                    "stat_type": leg.market,
                    "line": "" if leg.line is None else leg.line,
                    "side": leg.side,
                    "book_over": "",
                    "book_under": "",
                    "leg_odds": leg.odds,
                    "slip_odds": "",
                    "slip_multiplier": "",
                    "contract_price": "",
                    "fair_p": f"{leg.model_p:.6f}",
                    "injury_status": leg.injury_status,
                }
            )
    return rows


def _leg_line(leg: CardLeg) -> str:
    if leg.line is None:
        return ""
    return f" {leg.line:g}"


def _exposure_lines(tickets: list[CardTicket]) -> list[str]:
    """Unique legs, ticket-leg rows, and any leg that sits on more than one ticket."""

    rows = 0
    seen: dict[tuple[str, str, str, str], dict[str, object]] = {}
    for ticket in tickets:
        rows += len(ticket.legs)
        keys: set[tuple[str, str, str, str]] = set()
        for leg in ticket.legs:
            line = "" if leg.line is None else f"{leg.line:g}"
            keys.add((leg.player_name, leg.market, leg.side, line))
        for key in keys:
            bucket = seen.setdefault(key, {"ids": [], "stake": 0.0})
            ids = bucket["ids"]
            assert isinstance(ids, list)
            ids.append(ticket.ticket_id)
            bucket["stake"] = float(bucket["stake"]) + ticket.stake
    lines = [f"EXPOSURE unique_legs={len(seen)} ticket_leg_rows={rows}"]
    for key, bucket in seen.items():
        ids = bucket["ids"]
        assert isinstance(ids, list)
        if len(ids) <= 1:
            continue
        entity, market, side, line = key
        joined = ",".join(str(item) for item in ids)
        lines.append(
            "EXPOSURE_REPEAT "
            f"{entity} {market} {side} {line} tickets={joined} "
            f"stake={float(bucket['stake']):.2f}"
        )
    return lines


def format_card(card: dict[str, object]) -> str:
    core = card["core"]
    lotto = card["lotto"]
    assert isinstance(core, list) and isinstance(lotto, list)
    tickets: list[CardTicket] = list(core) + list(lotto)
    lotto_total = sum(ticket.stake for ticket in lotto)
    lines = [
        f"CeminiParlays card — {SLATE} (LIVE)",
        f"bankroll ${BANKROLL:.2f}; core ${CORE_BUDGET:.2f}; lotto ${lotto_total:.2f}",
        "",
    ]
    for ticket in tickets:
        lines.append(
            f"{ticket.ticket_id} [{ticket.tier}] ${ticket.stake:.2f} "
            f"{len(ticket.legs)}-leg x{ticket.decimal:.2f} "
            f"joint {ticket.joint_p:.4f} EV {ticket.ev:+.3f}"
        )
        for leg in ticket.legs:
            game = leg.game_id or f"{leg.team} vs {leg.opp}"
            lines.append(
                f"  {leg.player_name} {leg.side} {leg.market}{_leg_line(leg)} "
                f"({game}, {leg.kick_et}) {leg.odds:+d} "
                f"model {leg.model_p:.4f} edge {leg.edge:+.4f}"
            )
        lines.append("")
    total = sum(ticket.stake for ticket in tickets)
    lines.append(f"total spend ${total:.2f} of ${BANKROLL:.2f}")
    lines.extend(_exposure_lines(tickets))
    lines.append("do not submit — type every ticket in-app")
    return "\n".join(lines)


def _quarantine_section(card: dict[str, object]) -> str:
    excluded = card["excluded"]
    live = card["live"]
    dists = card["dists"]
    assert isinstance(excluded, list) and isinstance(dists, dict)
    stale = [leg for leg in excluded if leg.warn == STALE_ROLE_WARN]
    unique: list[EvaluatedLeg] = []
    seen: set[tuple[str, str, float]] = set()
    for leg in stale:
        key = (leg.line.player_key, leg.line.stat_type, float(leg.line.line))
        if key in seen:
            continue
        seen.add(key)
        unique.append(leg)

    starter: list[EvaluatedLeg] = []
    seen_qb: set[tuple[str, float]] = set()
    for leg in [*live, *excluded]:
        if getattr(leg, "warn", "") not in {"", "dropped", "no-model-marginal"}:
            continue
        if leg.line.stat_type != "pass_yds" or leg.model_p is not None:
            continue
        if (leg.line.player_key, "pass_yds") in dists:
            continue
        key = (leg.line.player_key, float(leg.line.line))
        if key in seen_qb:
            continue
        seen_qb.add(key)
        starter.append(leg)

    lines = [f"QUARANTINED {STALE_ROLE_WARN}: {len(unique)}"]
    for leg in unique:
        dist = dists.get((leg.line.player_key, leg.line.stat_type))
        median = dist.median if dist is not None else 0.0
        games = dist.games if dist is not None else 0
        reason = "model-vs-market"
        if (
            dist is not None
            and dist.median > 0.0
            and games <= STALE_SMALL_SAMPLE_GAMES
        ):
            if leg.line.line > STALE_LINE_RATIO * dist.median:
                reason = "line-vs-median"
            elif dist.median > STALE_LINE_RATIO * leg.line.line:
                reason = "median-vs-line"
        lines.append(
            f"  {leg.line.player_name} {leg.line.stat_type} {leg.line.side} "
            f"{leg.line.line:g} | median {median:g} games {games} | {reason}"
        )
    lines.append(
        f"STARTER_VOLUME_FILTER (pass_yds, no starter-volume sample): {len(starter)}"
    )
    for leg in starter:
        lines.append(f"  {leg.line.player_name} pass_yds {leg.line.line:g}")
    return "\n".join(lines)


def _top_legs_section(card: dict[str, object], limit: int = 10) -> str:
    live = card["live"]
    assert isinstance(live, list)
    legs = [
        leg
        for leg in live
        if leg.line.stat_type in CORE_MARKETS
        and leg.prop_edge is not None
        and leg.prop_edge > 0.0
    ]
    legs.sort(key=lambda leg: -(leg.prop_edge or 0.0))
    lines = [f"TOP {limit} CALIBRATED +EV LEGS"]
    for leg in legs[:limit]:
        game = f"{leg.line.team}@{leg.line.opponent}"
        lines.append(
            f"  {leg.line.player_name} ({game}) {leg.line.stat_type} "
            f"{leg.line.side} {leg.line.line:g} | {_displayed(leg)} "
            f"devig {leg.market_implied_p or 0.0:.4f} "
            f"model {leg.model_p or 0.0:.4f} edge {leg.prop_edge or 0.0:+.4f}"
        )
    return "\n".join(lines)


def _displayed(leg: EvaluatedLeg) -> str:
    odds = displayed_leg_odds(leg)
    return f"{odds:+d}" if odds is not None else "NO_PRICE"


def refresh_distributions(week_dir: Path = WEEK_DIR) -> int:
    """Rebuild the distributions CSV from the local play-by-play.

    The starter-volume filter runs here, so a relief-only QB game no longer
    drags a pass-yard median toward zero.
    """

    from ceminiparlays.slate_inputs import (
        RosterPerson,
        find_pbp,
        load_mean_book,
        write_distributions,
    )

    pbp = find_pbp()
    if pbp is None:
        raise FileNotFoundError("no local pbp_2026.parquet found")
    book = load_mean_book(pbp, before_week=14, slate=date(2026, 12, 13))
    roster: list[RosterPerson] = []
    with (week_dir / f"roster_{SLATE}.csv").open(newline="", encoding="utf-8") as handle:
        for raw in csv.DictReader(handle):
            roster.append(
                RosterPerson(
                    player=raw.get("player", ""),
                    team=raw.get("team", ""),
                    pos=raw.get("pos", ""),
                    roster_status=raw.get("roster_status", ""),
                    source=raw.get("source", ""),
                    retrieved=raw.get("retrieved", ""),
                    injury_status=raw.get("injury_status", ""),
                )
            )
    return write_distributions(week_dir / f"distributions_{SLATE}.csv", book, roster)


def write_artifacts(card: dict[str, object], week_dir: Path = WEEK_DIR) -> list[Path]:
    core = card["core"]
    lotto = card["lotto"]
    assert isinstance(core, list) and isinstance(lotto, list)
    tickets: list[CardTicket] = list(core) + list(lotto)
    env_path = week_dir / "environment.csv"
    environment = read_environment(env_path) if env_path.is_file() else {}
    if env_path.is_file():
        require_complete_env_odds(environment)
    written: list[Path] = []

    payload = {"paper": False, "legs": prelock_legs(tickets), "warnings": []}
    for name in (f"prelock_{SLATE}.json", "prelock.json"):
        path = week_dir / name
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        written.append(path)

    ledger_path = week_dir / f"ledger_{SLATE}.csv"
    write_csv(ledger_path, ledger_rows(tickets), LEDGER_FIELDS)
    written.append(ledger_path)

    card_csv = week_dir / f"hardrock_card_{SLATE}.csv"
    write_csv(card_csv, prelock_card_rows(tickets), list(PRELOCK_CARD_FIELDS))
    written.append(card_csv)

    text = format_card(card)
    for name in (f"card_{SLATE}.md", "card.txt"):
        path = week_dir / name
        path.write_text(text + "\n", encoding="utf-8")
        written.append(path)

    for index, ticket in enumerate(tickets, start=1):
        path = week_dir / f"ticket-{index:03d}.csv"
        write_csv(path, card_rows([ticket]), TICKET_FIELDS)
        written.append(path)
    if env_path.is_file():
        status_path = week_dir / f"status_{SLATE}.json"
        write_env_status(status_path, environment, SLATE)
        written.append(status_path)
        written.extend(
            sync_named_files(
                [
                    week_dir / f"prelock_{SLATE}.json",
                    card_csv,
                    env_path,
                    status_path,
                ],
                SLATE,
                default_sync_roots(),
            )
        )
    return written


def format_report(card: dict[str, object]) -> str:
    return "\n\n".join(
        [
            _quarantine_section(card),
            _top_legs_section(card),
            format_card(card),
        ]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Week 14 live card")
    parser.add_argument("--week-dir", type=Path, default=WEEK_DIR)
    parser.add_argument(
        "--refresh-distributions",
        action="store_true",
        help="Rebuild distributions from the local pbp before composing",
    )
    args = parser.parse_args(argv)
    if args.refresh_distributions:
        count = refresh_distributions(args.week_dir)
        print(f"distributions refreshed: {count} rows")
    card = build_card(args.week_dir)
    paths = write_artifacts(card, args.week_dir)
    print(format_report(card))
    print("wrote:")
    for path in paths:
        print(f"  {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
