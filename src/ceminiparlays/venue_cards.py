"""Hard Rock and Underdog card builders with a hard +EV floor.

A ticket at or under ``min_ticket_ev`` is dropped. A leg under ``min_leg_edge``
drops its ticket. The builders do not fill the leftover budget with a negative
ticket. The unspent dollars are printed as ``UNUSED_BUDGET_USD``.

The same pass looks for one player on both venues with opposite sides of a
correlated stat family. The default is a ``CROSS_VENUE_CONFLICT`` warning.
``block_conflicts`` drops the leg on the lower-EV ticket.

This module does not open a socket and it does not submit a bet. It does not
rewrite an archived Week 11 or Week 12 slip.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from ceminiparlays.sunday_card import norm_name

DEFAULT_MIN_TICKET_EV = 0.02
DEFAULT_MIN_LEG_EDGE = 0.0
MIN_PARLAY_LEGS = 2

_OVER = {"over", "more", "higher", "o", "yes"}
_UNDER = {"under", "less", "lower", "u", "no"}


def stat_family(market: str) -> str:
    """The correlated family for one stat. Unknown stats stay their own family."""

    token = (market or "").strip().lower()
    if token in {"receptions", "rec_yds"} or token.startswith(("receptions_", "rec_yds")):
        return "receiving"
    if token == "rush_yds" or token.startswith("rush_yds"):
        return "rushing"
    if token == "pass_yds" or token.startswith(("pass_yds", "pass_td")):
        return "passing"
    return token


def _direction(side: str) -> str:
    token = (side or "").strip().lower()
    if token in _OVER:
        return "over"
    if token in _UNDER:
        return "under"
    return token


def _cents(usd: float) -> int:
    return int(round(float(usd) * 100))


@dataclass(frozen=True)
class CardLeg:
    player: str
    market: str
    side: str
    edge: float
    venue: str


@dataclass(frozen=True)
class CardTicket:
    ticket_id: str
    venue: str
    stake_usd: float
    ticket_ev: float
    legs: tuple[CardLeg, ...]


@dataclass(frozen=True)
class VenueFill:
    venue: str
    tickets: tuple[CardTicket, ...]
    budget_usd: float
    spent_usd: float
    unused_usd: float


@dataclass(frozen=True)
class CrossVenueConflict:
    player: str
    family: str
    hardrock_ticket: str
    hardrock_market: str
    hardrock_side: str
    hardrock_ev: float
    underdog_ticket: str
    underdog_market: str
    underdog_side: str
    underdog_ev: float

    def line(self) -> str:
        """One stdout and markdown line. Both stat phrases stay visible."""

        return (
            "CROSS_VENUE_CONFLICT "
            f"{self.player} "
            f"hardrock {self.hardrock_ticket} {self.hardrock_market} {self.hardrock_side} "
            f"vs underdog {self.underdog_ticket} {self.underdog_market} {self.underdog_side}"
        )


@dataclass(frozen=True)
class DualCard:
    hardrock: VenueFill
    underdog: VenueFill
    conflicts: tuple[CrossVenueConflict, ...]
    markdown: str

    @property
    def unused_line(self) -> str:
        return unused_budget_line((self.hardrock, self.underdog))


def ticket_block_reason(
    ticket: CardTicket,
    *,
    min_ticket_ev: float = DEFAULT_MIN_TICKET_EV,
    min_leg_edge: float = DEFAULT_MIN_LEG_EDGE,
) -> str:
    """Why a ticket is out. An empty string means the ticket qualifies."""

    if ticket.ticket_ev <= min_ticket_ev:
        return "ticket_ev"
    for leg in ticket.legs:
        if leg.edge < min_leg_edge:
            return "leg_edge"
    if len(ticket.legs) < MIN_PARLAY_LEGS:
        return "legs"
    return ""


def fill_venue(
    tickets: list[CardTicket],
    *,
    venue: str,
    budget_usd: float,
    min_ticket_ev: float = DEFAULT_MIN_TICKET_EV,
    min_leg_edge: float = DEFAULT_MIN_LEG_EDGE,
) -> VenueFill:
    """Take qualifying tickets until the budget is used. Do not pad with -EV."""

    if budget_usd < 0:
        raise ValueError("budget_usd must be zero or positive")
    budget_cents = _cents(budget_usd)
    ordered = sorted(
        (ticket for ticket in tickets if ticket.venue == venue),
        key=lambda ticket: (-ticket.ticket_ev, ticket.ticket_id),
    )
    chosen: list[CardTicket] = []
    spent = 0
    for ticket in ordered:
        if ticket_block_reason(
            ticket, min_ticket_ev=min_ticket_ev, min_leg_edge=min_leg_edge
        ):
            continue
        stake = _cents(ticket.stake_usd)
        if stake <= 0:
            raise ValueError(f"{ticket.ticket_id} stake must be positive")
        if spent + stake > budget_cents:
            continue
        chosen.append(ticket)
        spent += stake
    return VenueFill(
        venue=venue,
        tickets=tuple(chosen),
        budget_usd=budget_cents / 100,
        spent_usd=spent / 100,
        unused_usd=(budget_cents - spent) / 100,
    )


def build_hardrock_card(
    tickets: list[CardTicket],
    *,
    budget_usd: float,
    min_ticket_ev: float = DEFAULT_MIN_TICKET_EV,
    min_leg_edge: float = DEFAULT_MIN_LEG_EDGE,
) -> VenueFill:
    """The Hard Rock card. Core slips use ``min_leg_edge`` 0.0 unless set."""

    return fill_venue(
        tickets,
        venue="hardrock",
        budget_usd=budget_usd,
        min_ticket_ev=min_ticket_ev,
        min_leg_edge=min_leg_edge,
    )


def build_underdog_card(
    tickets: list[CardTicket],
    *,
    budget_usd: float,
    min_ticket_ev: float = DEFAULT_MIN_TICKET_EV,
    min_leg_edge: float = DEFAULT_MIN_LEG_EDGE,
) -> VenueFill:
    """The Underdog card. The same floors apply. Leftover budget stays unspent."""

    return fill_venue(
        tickets,
        venue="underdog",
        budget_usd=budget_usd,
        min_ticket_ev=min_ticket_ev,
        min_leg_edge=min_leg_edge,
    )


def cross_venue_conflicts(
    hardrock: VenueFill,
    underdog: VenueFill,
) -> list[CrossVenueConflict]:
    """Opposite sides of one stat family for one player on both venues."""

    found: list[CrossVenueConflict] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    for left in hardrock.tickets:
        for right in underdog.tickets:
            for left_leg in left.legs:
                for right_leg in right.legs:
                    player = norm_name(left_leg.player)
                    if not player or player != norm_name(right_leg.player):
                        continue
                    family = stat_family(left_leg.market)
                    if family != stat_family(right_leg.market):
                        continue
                    left_side = _direction(left_leg.side)
                    right_side = _direction(right_leg.side)
                    if left_side == right_side or left_side not in {"over", "under"}:
                        continue
                    if right_side not in {"over", "under"}:
                        continue
                    key = (player, family, left.ticket_id, right.ticket_id, left_leg.market)
                    if key in seen:
                        continue
                    seen.add(key)
                    found.append(
                        CrossVenueConflict(
                            player=left_leg.player,
                            family=family,
                            hardrock_ticket=left.ticket_id,
                            hardrock_market=left_leg.market,
                            hardrock_side=left_side,
                            hardrock_ev=left.ticket_ev,
                            underdog_ticket=right.ticket_id,
                            underdog_market=right_leg.market,
                            underdog_side=right_side,
                            underdog_ev=right.ticket_ev,
                        )
                    )
    return found


def _without_leg(ticket: CardTicket, player: str, market: str, side: str) -> CardTicket | None:
    target = norm_name(player)
    kept = tuple(
        leg
        for leg in ticket.legs
        if not (
            norm_name(leg.player) == target
            and leg.market == market
            and _direction(leg.side) == side
        )
    )
    if len(kept) == len(ticket.legs):
        return ticket
    if len(kept) < MIN_PARLAY_LEGS:
        return None
    return CardTicket(
        ticket_id=ticket.ticket_id,
        venue=ticket.venue,
        stake_usd=ticket.stake_usd,
        ticket_ev=ticket.ticket_ev,
        legs=kept,
    )


def _apply_blocks(fill: VenueFill, drop: dict[str, list[tuple[str, str, str]]]) -> VenueFill:
    kept: list[CardTicket] = []
    spent = 0
    for ticket in fill.tickets:
        current: CardTicket | None = ticket
        for player, market, side in drop.get(ticket.ticket_id, []):
            if current is None:
                break
            current = _without_leg(current, player, market, side)
        if current is None:
            continue
        kept.append(current)
        spent += _cents(current.stake_usd)
    budget = _cents(fill.budget_usd)
    return VenueFill(
        venue=fill.venue,
        tickets=tuple(kept),
        budget_usd=fill.budget_usd,
        spent_usd=spent / 100,
        unused_usd=(budget - spent) / 100,
    )


def block_cross_venue_conflicts(
    hardrock: VenueFill,
    underdog: VenueFill,
    conflicts: list[CrossVenueConflict],
) -> tuple[VenueFill, VenueFill]:
    """Drop the conflicting leg on the lower-EV ticket. A 1-leg ticket is dropped."""

    drops: dict[str, dict[str, list[tuple[str, str, str]]]] = {
        "hardrock": {},
        "underdog": {},
    }
    for conflict in conflicts:
        if conflict.hardrock_ev < conflict.underdog_ev:
            venue = "hardrock"
            ticket_id = conflict.hardrock_ticket
            market = conflict.hardrock_market
            side = conflict.hardrock_side
        else:
            venue = "underdog"
            ticket_id = conflict.underdog_ticket
            market = conflict.underdog_market
            side = conflict.underdog_side
        drops[venue].setdefault(ticket_id, []).append((conflict.player, market, side))
    return (
        _apply_blocks(hardrock, drops["hardrock"]),
        _apply_blocks(underdog, drops["underdog"]),
    )


def unused_budget_line(fills: tuple[VenueFill, ...] | list[VenueFill]) -> str:
    parts = [f"{fill.venue}={fill.unused_usd:.2f}" for fill in fills]
    return "UNUSED_BUDGET_USD " + " ".join(parts)


def render_card_markdown(
    hardrock: VenueFill,
    underdog: VenueFill,
    conflicts: list[CrossVenueConflict],
) -> str:
    """The card note. Conflicts stay in the file even when a leg was dropped."""

    lines = [
        "# Dual-venue card",
        "",
        "Do not submit a bet from this file. Type any ticket yourself.",
        unused_budget_line((hardrock, underdog)),
        "",
    ]
    if conflicts:
        lines.append("## Cross-venue conflicts")
        lines.append("")
        lines.extend(conflict.line() for conflict in conflicts)
        lines.append("")
    for fill in (hardrock, underdog):
        lines.append(f"## {fill.venue}")
        lines.append("")
        if not fill.tickets:
            lines.append("(no qualifying ticket)")
        for ticket in fill.tickets:
            legs = "; ".join(
                f"{leg.player} {leg.market} {leg.side}" for leg in ticket.legs
            )
            lines.append(
                f"{ticket.ticket_id} ${ticket.stake_usd:.2f} EV {ticket.ticket_ev:.4f}: {legs}"
            )
        lines.append("")
    return "\n".join(lines)


def build_dual_card(
    tickets: list[CardTicket],
    *,
    hardrock_budget: float,
    underdog_budget: float,
    min_ticket_ev: float = DEFAULT_MIN_TICKET_EV,
    min_leg_edge: float = DEFAULT_MIN_LEG_EDGE,
    block_conflicts: bool = False,
) -> DualCard:
    """Build both cards, then warn or drop a cross-venue conflict."""

    hardrock = build_hardrock_card(
        tickets,
        budget_usd=hardrock_budget,
        min_ticket_ev=min_ticket_ev,
        min_leg_edge=min_leg_edge,
    )
    underdog = build_underdog_card(
        tickets,
        budget_usd=underdog_budget,
        min_ticket_ev=min_ticket_ev,
        min_leg_edge=min_leg_edge,
    )
    conflicts = cross_venue_conflicts(hardrock, underdog)
    if block_conflicts and conflicts:
        hardrock, underdog = block_cross_venue_conflicts(hardrock, underdog, conflicts)
    markdown = render_card_markdown(hardrock, underdog, conflicts)
    return DualCard(
        hardrock=hardrock,
        underdog=underdog,
        conflicts=tuple(conflicts),
        markdown=markdown,
    )


_CANDIDATE_FIELDS = (
    "venue",
    "ticket_id",
    "stake_usd",
    "ticket_ev",
    "player",
    "market",
    "side",
    "edge",
)


def load_candidate_csv(path: Path) -> list[CardTicket]:
    """Read one row per leg. Rows that share a ticket id become one ticket."""

    resolved = Path(path)
    grouped: dict[tuple[str, str], list[dict[str, str]]] = {}
    order: list[tuple[str, str]] = []
    with resolved.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = [field for field in _CANDIDATE_FIELDS if field not in (reader.fieldnames or [])]
        if missing:
            raise ValueError("candidate CSV is missing columns: " + ", ".join(missing))
        for raw in reader:
            venue = (raw.get("venue") or "").strip().lower()
            ticket_id = (raw.get("ticket_id") or "").strip()
            if not venue or not ticket_id:
                raise ValueError("each candidate row needs a venue and a ticket_id")
            key = (venue, ticket_id)
            if key not in grouped:
                order.append(key)
                grouped[key] = []
            grouped[key].append(raw)
    tickets: list[CardTicket] = []
    for venue, ticket_id in order:
        rows = grouped[(venue, ticket_id)]
        stakes = {float(row["stake_usd"]) for row in rows}
        evs = {float(row["ticket_ev"]) for row in rows}
        if len(stakes) != 1 or len(evs) != 1:
            raise ValueError(f"{ticket_id} stake or ticket_ev differs across legs")
        legs = tuple(
            CardLeg(
                player=row["player"].strip(),
                market=row["market"].strip(),
                side=row["side"].strip(),
                edge=float(row["edge"]),
                venue=venue,
            )
            for row in rows
        )
        tickets.append(
            CardTicket(
                ticket_id=ticket_id,
                venue=venue,
                stake_usd=stakes.pop(),
                ticket_ev=evs.pop(),
                legs=legs,
            )
        )
    return tickets
