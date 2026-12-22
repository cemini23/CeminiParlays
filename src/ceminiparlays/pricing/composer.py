"""Promo-optimized parlay composition.

Hard rules:

* Core tickets carry 2 or 3 legs. Lotto tickets carry at most 4. No 5+ leg
  SGPMAX or mega-parlay is ever emitted.
* A profit boost applies to net profit only:
  ``return = stake + stake * (decimal_odds - 1) * (1 + boost_pct / 100)``.
* Unboosted bankroll dollars need at least ``+3.0%`` combined EV against the
  sharp no-vig consensus. If nothing clears, emit ``NO_BET / PASS`` instead of
  forcing negative-EV tickets. Paper tests can opt in to the fill.
* A ticket may not be a strict subset of another ticket on the card.
* ``max_leg_exposure`` caps the combined stake on one unique leg.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any

from ceminiparlays.names import fold_name
from ceminiparlays.odds import american_to_decimal

MAX_TICKET_LEGS = 4
CORE_MIN_LEGS = 2
CORE_MAX_LEGS = 3
LOTTO_MAX_LEGS = 4
DEFAULT_MIN_TICKET_EV = 0.03
DEFAULT_BOOST_MIN_ODDS = -120
DEFAULT_BOOST_MAX_ODDS = 115
TOP_DOWN_MIN_BOOST_EV = 0.08
TOP_DOWN_MIN_ARB_EV = 0.03
NO_BET_LABEL = "NO_BET / PASS"


class TicketSubsetError(ValueError):
    """Two tickets on one card share a strict subset relationship."""


def _attr(obj: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if isinstance(obj, Mapping):
            if name in obj and obj[name] is not None:
                return obj[name]
        else:
            value = getattr(obj, name, None)
            if value is not None:
                return value
    return default


def _leg_attr(obj: Any, *names: str, default: Any = None) -> Any:
    """Read an attribute from a flat candidate or a nested ``leg.line`` object."""

    value = _attr(obj, *names, default=None)
    if value is not None:
        return value
    nested = getattr(obj, "line", None)
    if nested is not None and not isinstance(obj, Mapping):
        value = _attr(nested, *names, default=None)
        if value is not None:
            return value
    return default


def _odds(obj: Any) -> int | None:
    value = _leg_attr(obj, "odds", "american_odds", "target_odds", "book_american_odds")
    if value in (None, ""):
        return None
    try:
        odds = int(round(float(str(value).replace("+", ""))))
    except ValueError:
        return None
    if odds == 0 or -100 < odds < 100:
        return None
    return odds


def _price_window_ok(odds: int | None, low: int | None, high: int | None) -> bool:
    if odds is None:
        return False
    if low is not None and odds < low:
        return False
    if high is not None and odds > high:
        return False
    return True


def effective_decimal(decimal_odds: float, boost_pct: float = 0.0) -> float:
    """Effective decimal after a profit boost on net profit only."""

    if decimal_odds <= 1.0:
        raise ValueError("decimal odds must be greater than 1")
    return 1.0 + (float(decimal_odds) - 1.0) * (1.0 + float(boost_pct) / 100.0)


def boosted_return(stake: float, decimal_odds: float, boost_pct: float = 0.0) -> float:
    """Total return from the Hard Rock profit-boost formula."""

    return float(stake) * effective_decimal(decimal_odds, boost_pct)


def boosted_profit(stake: float, decimal_odds: float, boost_pct: float = 0.0) -> float:
    return float(stake) * (effective_decimal(decimal_odds, boost_pct) - 1.0)


def ticket_decimal(legs: Sequence[Any]) -> float:
    decimal = 1.0
    for leg in legs:
        odds = _odds(leg)
        if odds is None:
            raise ValueError(f"leg has no legal American odds: {leg!r}")
        decimal *= american_to_decimal(odds)
    return decimal


def sharp_probability(leg: Any) -> float:
    """The sharp no-vig anchor for one side, falling back to p_final."""

    value = _attr(leg, "p_sharp_novig", "sharp_prob", "sharp_probability", "p_final", "prob")
    if value is None:
        raise ValueError("leg has no sharp consensus probability")
    return float(value)


def ticket_joint_probability(
    legs: Sequence[Any], *, probability: str = "sharp"
) -> float:
    joint = 1.0
    for leg in legs:
        if probability == "sharp":
            joint *= sharp_probability(leg)
        else:
            value = _attr(leg, "p_final", "p_diy", "prob")
            joint *= sharp_probability(leg) if value is None else float(value)
    return joint


def ticket_ev(
    legs: Sequence[Any],
    *,
    boost_pct: float = 0.0,
    probability: str = "sharp",
) -> float:
    decimal = ticket_decimal(legs)
    joint = ticket_joint_probability(legs, probability=probability)
    return joint * effective_decimal(decimal, boost_pct) - 1.0


def validate_leg_count(legs: Sequence[Any], *, tier: str = "core") -> None:
    """Raise when a ticket breaks the hard core/lotto leg-count ceiling."""

    count = len(legs)
    token = str(tier or "core").strip().lower()
    if count > MAX_TICKET_LEGS:
        raise ValueError(f"a ticket may carry at most {MAX_TICKET_LEGS} legs; got {count}")
    if token == "core":
        if not CORE_MIN_LEGS <= count <= CORE_MAX_LEGS:
            raise ValueError(
                f"a core ticket needs {CORE_MIN_LEGS}-{CORE_MAX_LEGS} legs; got {count}"
            )
    elif token == "lotto":
        if count > LOTTO_MAX_LEGS:
            raise ValueError(
                f"a lotto ticket may carry at most {LOTTO_MAX_LEGS} legs; got {count}"
            )
    else:
        raise ValueError(f"unknown ticket tier: {tier}")


def _leg_signature(leg: Any) -> tuple[str, str, str, str]:
    player = str(
        _leg_attr(leg, "player_key", "player_name", "player", "entity", default="")
    ).strip()
    if not player:
        player = fold_name(str(_leg_attr(leg, "player_name", "player", default="")))
    line = _leg_attr(leg, "line")
    if line is not None and not isinstance(line, (int, float, str)) and hasattr(line, "line"):
        line = getattr(line, "line", None)
    line_text = "" if line is None else f"{float(line):g}"
    return (
        player or fold_name(str(_leg_attr(leg, "player_name", "player", default=""))),
        str(_leg_attr(leg, "market", "stat_type", default="")),
        str(_leg_attr(leg, "side", default="")).lower(),
        line_text,
    )


def ticket_signature(ticket: Any) -> frozenset[tuple[str, str, str, str]]:
    legs = _attr(ticket, "legs", default=ticket)
    return frozenset(_leg_signature(leg) for leg in legs)


def is_strict_subset(left: Any, right: Any) -> bool:
    a = ticket_signature(left)
    b = ticket_signature(right)
    return a < b


def find_subset_tickets(tickets: Sequence[Any]) -> list[tuple[int, int]]:
    """Return ``(i, j)`` pairs where ticket ``i`` is a strict subset of ``j``."""

    hits: list[tuple[int, int]] = []
    for i, left in enumerate(tickets):
        for j, right in enumerate(tickets):
            if i == j:
                continue
            if is_strict_subset(left, right):
                hits.append((i, j))
    return hits


def validate_no_subset_tickets(tickets: Sequence[Any]) -> None:
    hits = find_subset_tickets(tickets)
    if hits:
        i, j = hits[0]
        raise TicketSubsetError(
            f"TICKET_SUBSET ticket {i + 1} is a strict subset of ticket {j + 1}"
        )


def _eligible(
    legs: Sequence[Any],
    *,
    min_odds: int | None,
    max_odds: int | None,
    max_width_cents: int | None,
    min_sharp_books: int | None,
    require_approved: bool,
    require_price_arb: bool = False,
) -> list[Any]:
    out: list[Any] = []
    seen: set[tuple[str, str, str, str]] = set()
    for leg in legs:
        if require_approved:
            approved = _attr(leg, "approved")
            rejected = _attr(leg, "rejected", default=False)
            if approved is False or bool(rejected):
                continue
        if require_price_arb and not bool(_leg_attr(leg, "price_arb", default=False)):
            continue
        odds = _odds(leg)
        if not _price_window_ok(odds, min_odds, max_odds):
            continue
        width = _leg_attr(leg, "width_cents", "market_width_cents")
        if max_width_cents is not None and width is not None and int(width) > max_width_cents:
            continue
        books = _leg_attr(leg, "n_sharp_books", "n_books", "market_books")
        if min_sharp_books is not None and books is not None and int(books) < min_sharp_books:
            continue
        try:
            sharp = sharp_probability(leg)
        except ValueError:
            continue
        if not 0.0 < sharp < 1.0:
            continue
        key = _leg_signature(leg)
        if key in seen:
            continue
        seen.add(key)
        out.append(leg)
    out.sort(
        key=lambda leg: (
            -sharp_probability(leg),
            _attr(leg, "width_cents", "market_width_cents", default=999),
            -float(_attr(leg, "p_final", default=sharp_probability(leg))),
            _odds(leg) or 0,
        )
    )
    return out


def _duplicate_players(combo: Sequence[Any]) -> bool:
    players = []
    for leg in combo:
        player = str(
            _leg_attr(leg, "player_key", "player_name", "player", default="")
        ).strip()
        if player:
            players.append(player)
    return len(players) != len(set(players))


@dataclass(frozen=True)
class ComposerTicket:
    legs: tuple[Any, ...]
    size: int
    decimal_odds: float
    effective_decimal: float
    joint_prob: float
    ev: float
    unboosted_ev: float
    boost_pct: float = 0.0
    stake: float | None = None
    boosted_return: float | None = None
    tier: str = "core"

    @property
    def profit(self) -> float | None:
        if self.stake is None or self.boosted_return is None:
            return None
        return self.boosted_return - self.stake


@dataclass
class ComposerResult:
    decision: str
    tickets: tuple[ComposerTicket, ...] = ()
    boost_pct: float = 0.0
    min_ticket_ev: float = DEFAULT_MIN_TICKET_EV
    max_boost_stake: float | None = None
    paper: bool = False
    message: str = ""
    rejected: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def no_bet(self) -> bool:
        return not self.tickets

    @property
    def label(self) -> str:
        return NO_BET_LABEL if self.no_bet else "BET"

    def __str__(self) -> str:
        return self.message or self.label


def _make_ticket(
    combo: Sequence[Any],
    *,
    boost_pct: float,
    stake: float | None,
    tier: str = "core",
) -> ComposerTicket:
    validate_leg_count(combo, tier=tier)
    decimal = ticket_decimal(combo)
    effective = effective_decimal(decimal, boost_pct)
    joint = ticket_joint_probability(combo, probability="sharp")
    return ComposerTicket(
        legs=tuple(combo),
        size=len(combo),
        decimal_odds=decimal,
        effective_decimal=effective,
        joint_prob=joint,
        ev=joint * effective - 1.0,
        unboosted_ev=joint * decimal - 1.0,
        boost_pct=float(boost_pct),
        stake=stake,
        boosted_return=None if stake is None else float(stake) * effective,
        tier=tier,
    )


def _stake_for(
    stake: float | None,
    max_boost_stake: float | None,
) -> float | None:
    if stake is None:
        return None
    value = float(stake)
    if max_boost_stake is not None and max_boost_stake > 0.0:
        value = min(value, float(max_boost_stake))
    return value


def optimize_boosted_ticket(
    legs: Sequence[Any],
    *,
    boost_pct: float = 30.0,
    sizes: Sequence[int] = (2, 3),
    stake: float | None = None,
    max_boost_stake: float | None = None,
    min_odds: int | None = DEFAULT_BOOST_MIN_ODDS,
    max_odds: int | None = DEFAULT_BOOST_MAX_ODDS,
    max_width_cents: int | None = 35,
    min_sharp_books: int | None = 2,
    require_approved: bool = True,
    min_boosted_ev: float = 0.0,
    top_down_only: bool = False,
    tier: str = "core",
) -> ComposerTicket | None:
    """Build the best 2- or 3-leg boosted ticket.

    Legs lie inside the low-vig ``-120`` to ``+115`` window and rank by the
    highest sharp-consensus probability. The chosen ticket maximizes the
    boost-adjusted true EV against the sharp no-vig probability.
    """

    threshold = float(min_boosted_ev)
    if top_down_only:
        threshold = max(threshold, TOP_DOWN_MIN_BOOST_EV)
    pool = _eligible(
        legs,
        min_odds=min_odds,
        max_odds=max_odds,
        max_width_cents=max_width_cents,
        min_sharp_books=min_sharp_books,
        require_approved=require_approved,
    )
    if len(pool) < min(sizes):
        return None
    # Keep the combination space cheap without dropping the sharpest legs.
    pool = pool[:12]
    ticket_stake = _stake_for(stake, max_boost_stake)
    best: ComposerTicket | None = None
    for size in sizes:
        if size > MAX_TICKET_LEGS or size < 2:
            continue
        for combo in combinations(pool, size):
            if _duplicate_players(combo):
                continue
            try:
                ticket = _make_ticket(
                    combo,
                    boost_pct=boost_pct,
                    stake=ticket_stake,
                    tier="core" if size <= CORE_MAX_LEGS else tier,
                )
            except ValueError:
                continue
            if best is None:
                best = ticket
                continue
            if ticket.ev > best.ev + 1e-12:
                best = ticket
            elif abs(ticket.ev - best.ev) <= 1e-12 and ticket.size < best.size:
                best = ticket
    if best is None or best.ev + 1e-12 < threshold:
        return None
    return best


def _exposure_ok(
    signature: frozenset[tuple[str, str, str, str]],
    exposure: Mapping[tuple[str, str, str, str], float],
    stake: float,
    max_leg_exposure: float | None,
) -> bool:
    if max_leg_exposure is None:
        return True
    return all(
        exposure.get(key, 0.0) + stake <= float(max_leg_exposure) + 1e-9
        for key in signature
    )


def _record_exposure(
    signature: frozenset[tuple[str, str, str, str]],
    exposure: dict[tuple[str, str, str, str], float],
    stake: float,
) -> None:
    for key in signature:
        exposure[key] = exposure.get(key, 0.0) + stake


def _subset_blocked(
    signature: frozenset[tuple[str, str, str, str]],
    chosen_signatures: Sequence[frozenset[tuple[str, str, str, str]]],
) -> bool:
    for existing in chosen_signatures:
        if signature < existing or existing < signature:
            return True
    return False


def select_tickets(
    legs: Sequence[Any],
    *,
    n_tickets: int = 1,
    boost_pct: float = 0.0,
    max_boost_stake: float | None = None,
    stake: float = 1.0,
    min_ticket_ev: float = DEFAULT_MIN_TICKET_EV,
    min_boosted_ev: float = 0.0,
    top_down_only: bool = False,
    require_price_arb: bool = False,
    allow_paper_fill: bool = False,
    max_leg_exposure: float | None = None,
    sizes: Sequence[int] = (2, 3),
    tier: str = "core",
    min_odds: int | None = None,
    max_odds: int | None = None,
    max_width_cents: int | None = 35,
    min_sharp_books: int | None = 2,
) -> ComposerResult:
    """Select a disciplined card, or return ``NO_BET / PASS``.

    With ``boost_pct > 0`` the optimizer returns one boosted 2-3 leg ticket
    when its boosted EV is positive and its stake is capped at
    ``max_boost_stake``. Without a boost, only tickets at or above
    ``min_ticket_ev`` (default +3%) against the sharp consensus are emitted.
    ``allow_paper_fill`` is the explicit paper-test opt-in for negative-EV
    fills.
    """

    if n_tickets < 1:
        raise ValueError("n_tickets must be at least 1")
    if any(size > MAX_TICKET_LEGS for size in sizes):
        raise ValueError("a ticket may carry at most 4 legs; no 5+ leg SGPMAX")
    if str(tier).lower() == "core":
        sizes = tuple(size for size in sizes if CORE_MIN_LEGS <= size <= CORE_MAX_LEGS)
        if not sizes:
            sizes = (2, 3)

    if top_down_only:
        if boost_pct > 0.0:
            min_boosted_ev = max(float(min_boosted_ev), TOP_DOWN_MIN_BOOST_EV)
        else:
            require_price_arb = True
            min_ticket_ev = max(float(min_ticket_ev), TOP_DOWN_MIN_ARB_EV)

    if boost_pct > 0.0:
        threshold = max(float(min_boosted_ev), 0.0)
        ticket = optimize_boosted_ticket(
            legs,
            boost_pct=boost_pct,
            sizes=sizes,
            stake=stake,
            max_boost_stake=max_boost_stake,
            max_width_cents=max_width_cents,
            min_sharp_books=min_sharp_books,
            min_boosted_ev=threshold,
            top_down_only=top_down_only,
            tier=tier,
        )
        if ticket is None or ticket.ev <= 0.0 or ticket.ev + 1e-12 < threshold:
            return ComposerResult(
                decision="NO_BET",
                boost_pct=boost_pct,
                min_ticket_ev=min_ticket_ev,
                max_boost_stake=max_boost_stake,
                message=(
                    f"{NO_BET_LABEL}: no {boost_pct:g}% boosted 2-3 leg ticket "
                    f"clears {threshold:+.1%} sharp-consensus EV"
                ),
            )
        return ComposerResult(
            decision="BET",
            tickets=(ticket,),
            boost_pct=boost_pct,
            min_ticket_ev=min_ticket_ev,
            max_boost_stake=max_boost_stake,
            message=(
                f"BOOST_TICKET boost={boost_pct:g}% legs={ticket.size} "
                f"decimal={ticket.decimal_odds:.4f} effective={ticket.effective_decimal:.4f} "
                f"sharp_joint={ticket.joint_prob:.4f} ev={ticket.ev:+.4f}"
            ),
        )

    pool = _eligible(
        legs,
        min_odds=min_odds,
        max_odds=max_odds,
        max_width_cents=max_width_cents,
        min_sharp_books=min_sharp_books,
        require_approved=True,
        require_price_arb=require_price_arb,
    )
    if len(pool) < 2:
        reason = "price arbs" if require_price_arb else "sharp filters"
        return ComposerResult(
            decision="NO_BET",
            message=f"{NO_BET_LABEL}: fewer than two legs pass the {reason}",
        )
    pool = pool[:14]
    candidates: list[ComposerTicket] = []
    for size in sizes:
        if size < 2:
            continue
        for combo in combinations(pool, size):
            if _duplicate_players(combo):
                continue
            try:
                ticket = _make_ticket(combo, boost_pct=0.0, stake=None, tier=tier)
            except ValueError:
                continue
            if ticket.ev + 1e-12 < float(min_ticket_ev):
                continue
            candidates.append(ticket)
    candidates.sort(key=lambda item: (-item.ev, item.size, -item.joint_prob))
    chosen: list[ComposerTicket] = []
    signatures: list[frozenset[tuple[str, str, str, str]]] = []
    exposure: dict[tuple[str, str, str, str], float] = {}
    for ticket in candidates:
        if len(chosen) >= n_tickets:
            break
        sig = frozenset(_leg_signature(leg) for leg in ticket.legs)
        if _subset_blocked(sig, signatures):
            continue
        ticket_stake = _stake_for(stake, max_boost_stake)
        if not _exposure_ok(sig, exposure, float(ticket_stake or 0.0), max_leg_exposure):
            continue
        chosen.append(
            ComposerTicket(
                legs=ticket.legs,
                size=ticket.size,
                decimal_odds=ticket.decimal_odds,
                effective_decimal=ticket.effective_decimal,
                joint_prob=ticket.joint_prob,
                ev=ticket.ev,
                unboosted_ev=ticket.unboosted_ev,
                boost_pct=0.0,
                stake=ticket_stake,
                boosted_return=None if ticket_stake is None else float(ticket_stake),
                tier=ticket.tier,
            )
        )
        signatures.append(sig)
        _record_exposure(sig, exposure, float(ticket_stake or 0.0))
    if chosen:
        validate_no_subset_tickets(chosen)
        return ComposerResult(
            decision="BET",
            tickets=tuple(chosen),
            message=(
                f"SHARP_CONSENSUS_BET tickets={len(chosen)} min_ev={min_ticket_ev:+.3f} "
                f"best_ev={chosen[0].ev:+.4f}"
            ),
        )
    if allow_paper_fill:
        fill: list[ComposerTicket] = []
        for size in sizes:
            for combo in combinations(pool, size):
                if _duplicate_players(combo):
                    continue
                try:
                    ticket = _make_ticket(combo, boost_pct=0.0, stake=None, tier=tier)
                except ValueError:
                    continue
                sig = frozenset(_leg_signature(leg) for leg in ticket.legs)
                if _subset_blocked(sig, [ticket_signature(item) for item in fill]):
                    continue
                fill.append(ticket)
                if len(fill) >= n_tickets:
                    break
            if len(fill) >= n_tickets:
                break
        fill.sort(key=lambda item: -item.ev)
        fill = fill[:n_tickets]
        if fill:
            validate_no_subset_tickets(fill)
            return ComposerResult(
                decision="PAPER_FILL",
                tickets=tuple(fill),
                paper=True,
                message=(
                    f"PAPER_FILL tickets={len(fill)}: no ticket cleared "
                    f"{min_ticket_ev:+.3f} sharp EV; explicit paper opt-in used"
                ),
            )
    return ComposerResult(
        decision="NO_BET",
        message=(
            f"{NO_BET_LABEL}: no 2-3 leg ticket clears {min_ticket_ev:+.1%} "
            "EV against the sharp no-vig consensus"
        ),
    )


profit_boost_return = boosted_return
profit_boost_profit = boosted_profit
build_boosted_ticket = optimize_boosted_ticket
compose_boosted_or_no_bet = select_tickets
MIN_CORE_LEGS = CORE_MIN_LEGS
MAX_CORE_LEGS = CORE_MAX_LEGS
MAX_LOTTO_LEGS = LOTTO_MAX_LEGS


__all__ = [
    "CORE_MAX_LEGS",
    "CORE_MIN_LEGS",
    "MAX_CORE_LEGS",
    "MAX_LOTTO_LEGS",
    "MIN_CORE_LEGS",
    "build_boosted_ticket",
    "compose_boosted_or_no_bet",
    "profit_boost_profit",
    "profit_boost_return",
    "DEFAULT_BOOST_MAX_ODDS",
    "DEFAULT_BOOST_MIN_ODDS",
    "DEFAULT_MIN_TICKET_EV",
    "LOTTO_MAX_LEGS",
    "TOP_DOWN_MIN_ARB_EV",
    "TOP_DOWN_MIN_BOOST_EV",
    "MAX_TICKET_LEGS",
    "NO_BET_LABEL",
    "ComposerResult",
    "ComposerTicket",
    "TicketSubsetError",
    "boosted_profit",
    "boosted_return",
    "effective_decimal",
    "find_subset_tickets",
    "is_strict_subset",
    "optimize_boosted_ticket",
    "select_tickets",
    "sharp_probability",
    "ticket_decimal",
    "ticket_ev",
    "ticket_joint_probability",
    "ticket_signature",
    "validate_leg_count",
    "validate_no_subset_tickets",
]
