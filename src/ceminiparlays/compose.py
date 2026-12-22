"""Parlay composer: pick tickets from a ranked pool.

``compose_tickets`` is deterministic and file-only: it diversifies games, skips
illegal first-TD pairs, caps repeated ``stat_type`` values when asked, prefers
higher implied team totals when an environment file is present, and filters by
the American odds window. It never submits.
"""

from __future__ import annotations

import math
import re
import shutil
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from ceminiparlays.environment import Environment, env_for
from ceminiparlays.markets import GAME_STATS, is_banned_quarter_prop, is_first_td
from ceminiparlays.odds import american_to_decimal, american_to_implied
from ceminiparlays.prelock import NO_EVIDENCE, prelock_record, save_prelock_snapshot
from ceminiparlays.q4_checkdown import (
    q4_receptions_over_blocked,
    q4_receptions_under_blocked,
)
from ceminiparlays.slips import LESS_SIDES, MORE_SIDES, EvaluatedLeg
from ceminiparlays.pricing.composer import (  # noqa: F401
    CORE_MAX_LEGS,
    CORE_MIN_LEGS,
    LOTTO_MAX_LEGS,
    MAX_TICKET_LEGS,
    NO_BET_LABEL,
    ComposerResult,
    ComposerTicket,
    TicketSubsetError,
    boosted_profit,
    boosted_return,
    effective_decimal,
    find_subset_tickets,
    is_strict_subset,
    optimize_boosted_ticket,
    select_tickets,
    ticket_decimal,
    ticket_ev,
    validate_leg_count,
    validate_no_subset_tickets,
)

#: Largest pool the composer enumerates. 14 choose 5 is still tiny.
COMPOSE_POOL = 14
#: Env ``first_td`` values that mean the game has no first-touchdown prop.
NO_FIRST_TD = {"none", "no", "false"}
#: A same-player reception count and receiving-yards prop in one quarter.
_QUARTER_STAT = re.compile(r"^(?P<family>.+)_q(?P<quarter>[1-4])$")
_COLLINEAR_FAMILIES = frozenset({"receptions", "rec_yds"})
#: Book SGP tax for a naive leg product. Locked before the ranked table.
SGP_TAX_RHO = 0.15
SGP_TAX_WEIGHT = 0.55
#: One player prop may sit on at most this many tickets, singles included.
MAX_TICKETS_PER_PROP = 2
#: Live real-money cards stay at two legs unless the operator sets a size.
DEFAULT_LIVE_MAX_LEGS = 2
#: Worst American price kept on a live leg. A more expensive price is heavy juice.
DEFAULT_MAX_LIVE_JUICE = -125
#: A heavy-juice leg stays only when model edge is above this margin.
DEFAULT_LIVE_JUICE_MARGIN = 0.0
#: Quarter markets that stay on paper cards and off live cards.
LIVE_QUARTER_MARKETS = frozenset({"receptions_q4", "total_q3"})
#: Markets barred from every live card, independent of ``--live-strict``.
#: ``--allow-q4-receptions`` or ``--paper`` is the only way back in.
LIVE_EXCLUDED_MARKETS = frozenset({"receptions_q4"})
#: A quarter prop may not take more than this share of card stake or unit weight.
QUARTER_STAKE_SHARE = 0.30
#: One quarter market (for example ``receptions_q4``) may take at most this
#: share of the whole card. The week-11 recap set the cap at 40 percent.
QUARTER_MARKET_STAKE_SHARE = 0.40
#: A ticket may carry at most this many legs. No 5-leg or longer ticket ranks.
MAX_LEGS = 4
_SLATE_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass
class FilterDrops:
    """Counts of legs and combos removed before the card is full."""

    ev_floor: int = 0
    correlation_cap: int = 0
    exposure_cap: int = 0
    scratch_inactive: int = 0
    bench_blowout_q4: int = 0
    q4_direction: int = 0

    def format(self) -> str:
        return (
            "FILTER_DROPS "
            f"ev_floor={self.ev_floor} "
            f"correlation_cap={self.correlation_cap} "
            f"exposure_cap={self.exposure_cap} "
            f"scratch_inactive={self.scratch_inactive} "
            f"bench_blowout_q4={self.bench_blowout_q4} "
            f"q4_direction={self.q4_direction}"
        )


def tally_scratch_inactive(drops: FilterDrops, excluded: list) -> None:
    """Count scratch and inactive exclusions. Other warns stay in their own gate."""

    for leg in excluded:
        token = str(getattr(leg, "warn", "") or "").strip().lower()
        if token in {"scratch", "inactive"}:
            drops.scratch_inactive += 1


def first_td_available(environment: Environment | None, leg: EvaluatedLeg) -> bool:
    """False only when the matching env row says the game has no ``first_td``.

    A missing env row, a missing column, or a blank value all leave the leg
    eligible; only an explicit ``none`` / ``no`` / ``false`` bars it.
    """

    if not is_first_td(leg.line.stat_type):
        return True
    row = env_for(environment, leg.line.team, leg.line.opponent)
    if row is None:
        return True
    return (row.first_td or "").strip().lower() not in NO_FIRST_TD


def drop_unavailable_first_td(
    live: list[EvaluatedLeg],
    environment: Environment | None,
) -> list[EvaluatedLeg]:
    """Remove ``first_td`` legs whose env row bars the market. Order is kept."""

    return [leg for leg in live if first_td_available(environment, leg)]


def _game_key(leg: EvaluatedLeg) -> tuple[str, ...]:
    teams = tuple(sorted({leg.line.team, leg.line.opponent}))
    return teams or (leg.line.player_name,)


def _leg_key(leg: EvaluatedLeg) -> tuple[str, str, str]:
    return (
        leg.line.player_key or leg.line.player_name,
        leg.line.stat_type,
        leg.line.side,
    )


def _leg_line_key(leg: EvaluatedLeg) -> tuple[str, str, str, str]:
    """One ticket leg: entity, market, side, and the posted line."""

    entity = (leg.line.player_key or leg.line.player_name or "").strip()
    line = leg.line.line
    line_text = "" if line is None else f"{float(line):g}"
    return (entity, str(leg.line.stat_type), str(leg.line.side), line_text)


def _line_signature(
    combo: tuple[EvaluatedLeg, ...] | list[EvaluatedLeg],
) -> frozenset[tuple[str, str, str, str]]:
    """The exact lines on a combo. A different line is a different signature."""

    return frozenset(_leg_line_key(leg) for leg in combo)


def _over_shared_leg_cap(
    combo: tuple[EvaluatedLeg, ...] | list[EvaluatedLeg],
    line_counts: dict[tuple[str, str, str, str], int],
    cap: int,
) -> bool:
    """True when this combo would put one exact leg past ``cap`` tickets."""

    extra: dict[tuple[str, str, str, str], int] = {}
    for leg in combo:
        key = _leg_line_key(leg)
        extra[key] = extra.get(key, 0) + 1
        if line_counts.get(key, 0) + extra[key] > cap:
            return True
    return False


def shared_leg_warnings(
    tickets: list[list[EvaluatedLeg]],
    cap: int,
) -> list[str]:
    """Warn when the operator raised the shared-leg cap above one ticket.

    The default cap is one ticket per ``(entity, market, side, line)``.
    A higher cap is allowed, and each shared leg prints
    ``SHARED_LEG_CORRELATION`` so one miss is visible before lock.
    """

    if cap <= 1:
        return []
    seen: dict[tuple[str, str, str, str], list[int]] = {}
    for index, ticket in enumerate(tickets, start=1):
        for key in {_leg_line_key(leg) for leg in ticket}:
            bucket = seen.setdefault(key, [])
            if index not in bucket:
                bucket.append(index)
    warnings: list[str] = []
    for key, indexes in seen.items():
        if len(indexes) <= 1:
            continue
        entity, market, side, line = key
        joined = ", ".join(str(item) for item in indexes)
        warnings.append(
            "SHARED_LEG_CORRELATION "
            f"{entity} {market} {side} {line} on tickets {joined}. "
            "One miss can sink every ticket that carries this leg."
        )
    return warnings


def _composed_ticket_id(ticket: list[EvaluatedLeg], index: int) -> str:
    typed = {leg.line.ticket_id for leg in ticket if leg.line.ticket_id}
    return next(iter(typed)) if len(typed) == 1 else f"compose-{index:03d}"


def prelock_records(
    tickets: list[list[EvaluatedLeg]],
    *,
    paper: bool,
    tier: str = "",
) -> list[dict[str, object]]:
    """Displayed odds and model probabilities for every leg on the card."""

    records: list[dict[str, object]] = []
    for index, ticket in enumerate(tickets, start=1):
        ticket_id = _composed_ticket_id(ticket, index)
        for leg in ticket:
            odds = _side_price(leg)
            if odds is None:
                odds = leg.line.leg_odds
            model = leg.model_p if leg.model_p is not None else leg.fair_p
            records.append(
                prelock_record(
                    displayed_odds=odds,
                    model_prob=model,
                    market=leg.line.stat_type,
                    side=leg.line.side,
                    line=leg.line.line,
                    paper=paper,
                    entity=leg.line.player_key or leg.line.player_name,
                    tier=tier,
                    ticket_id=ticket_id,
                )
            )
    return records


def exposure_report(
    tickets: list[list[EvaluatedLeg]],
    stake_by_index: dict[int, float | None] | None = None,
) -> list[str]:
    """Unique legs, ticket-leg rows, and any leg that sits on more than one ticket.

    Stake is the sum of the ticket stakes that carry the leg. A missing stake
    prints ``unset``. One ticket contributes its stake once, even when the
    same leg is repeated inside that ticket.
    """

    rows = 0
    seen: dict[tuple[str, str, str, str], dict[str, object]] = {}
    for index, ticket in enumerate(tickets, start=1):
        stake = None if stake_by_index is None else stake_by_index.get(index)
        keys = {_leg_line_key(leg) for leg in ticket}
        rows += len(ticket)
        for key in keys:
            bucket = seen.setdefault(
                key, {"tickets": [], "stake": 0.0, "has_stake": False}
            )
            tickets_on = bucket["tickets"]
            assert isinstance(tickets_on, list)
            tickets_on.append(index)
            if stake is not None:
                bucket["stake"] = float(bucket["stake"]) + float(stake)
                bucket["has_stake"] = True
    lines = [f"EXPOSURE unique_legs={len(seen)} ticket_leg_rows={rows}"]
    for key, bucket in seen.items():
        indexes = bucket["tickets"]
        assert isinstance(indexes, list)
        if len(indexes) <= 1:
            continue
        entity, market, side, line = key
        if bucket["has_stake"]:
            stake_text = f"{float(bucket['stake']):.2f}"
        else:
            stake_text = "unset"
        joined = ",".join(str(item) for item in indexes)
        lines.append(
            "EXPOSURE_REPEAT "
            f"{entity} {market} {side} {line} tickets={joined} stake={stake_text}"
        )
    return lines


def leg_exposure_breaches(
    tickets: list[list[EvaluatedLeg]],
    stake_by_index: dict[int, float | None] | None,
    cap: float,
) -> list[str]:
    """Lines for a unique leg whose combined stake is above ``cap``."""

    notes: list[str] = []
    for line in exposure_report(tickets, stake_by_index):
        if not line.startswith("EXPOSURE_REPEAT "):
            continue
        stake_text = line.rsplit("stake=", 1)[-1]
        if stake_text == "unset":
            continue
        try:
            stake = float(stake_text)
        except ValueError:
            continue
        if stake > cap + 1e-9:
            notes.append(f"LEG_EXPOSURE_CAP {line} max={cap:.2f}")
    return notes


def _is_quarter_stat(stat: str) -> bool:
    text = str(stat or "")
    return text.endswith(("_q1", "_q2", "_q3", "_q4"))


def _within_card_caps(
    prop_counts: dict[tuple[str, str, str], int],
    quarter_units: dict[tuple[str, str, str], float],
    combo: tuple[EvaluatedLeg, ...] | list[EvaluatedLeg],
    n_tickets: int,
    max_leg_reuse: int = MAX_TICKETS_PER_PROP,
    quarter_markets: dict[str, float] | None = None,
) -> bool:
    """False when the combo would put a prop past ``max_leg_reuse`` or past 30%.

    The first ticket that carries a quarter prop is always allowed. A later
    ticket is allowed only when the prop stays at or under 30% of the
    requested card. Each ticket has unit weight 1. Dollar stakes use the
    same share on the week card. The default reuse cap is 2 tickets. When
    ``quarter_markets`` is passed, one quarter market (such as
    ``receptions_q4``) also stays at or under 40% of the card.
    """

    pending: dict[tuple[str, str, str], float] = {}
    cap = max_leg_reuse if max_leg_reuse >= 1 else MAX_TICKETS_PER_PROP
    for leg in combo:
        key = _leg_key(leg)
        if prop_counts.get(key, 0) + 1 > cap:
            return False
        if _is_quarter_stat(leg.line.stat_type):
            pending[key] = pending.get(key, 0.0) + 1.0
    total = float(n_tickets)
    for key, add in pending.items():
        current = quarter_units.get(key, 0.0)
        if current <= 0.0 or total <= 0.0:
            continue
        if (current + add) / total > QUARTER_STAKE_SHARE + 1e-12:
            return False
    if quarter_markets is not None:
        market_pending: dict[str, float] = {}
        for leg in combo:
            stat = str(leg.line.stat_type or "")
            if _is_quarter_stat(stat):
                market_pending[stat] = 1.0
        for stat, add in market_pending.items():
            current = quarter_markets.get(stat, 0.0)
            if current <= 0.0 or total <= 0.0:
                continue
            if (current + add) / total > QUARTER_MARKET_STAKE_SHARE + 1e-12:
                return False
    return True


def _note_card_caps(
    prop_counts: dict[tuple[str, str, str], int],
    quarter_units: dict[tuple[str, str, str], float],
    combo: tuple[EvaluatedLeg, ...] | list[EvaluatedLeg],
    quarter_markets: dict[str, float] | None = None,
) -> None:
    seen: set[tuple[str, str, str]] = set()
    seen_markets: set[str] = set()
    for leg in combo:
        key = _leg_key(leg)
        stat = str(leg.line.stat_type or "")
        if key not in seen:
            seen.add(key)
            prop_counts[key] = prop_counts.get(key, 0) + 1
            if _is_quarter_stat(stat):
                quarter_units[key] = quarter_units.get(key, 0.0) + 1.0
        if quarter_markets is not None and _is_quarter_stat(stat) and stat not in seen_markets:
            seen_markets.add(stat)
            quarter_markets[stat] = quarter_markets.get(stat, 0.0) + 1.0


def cap_live_slip_sizes(
    sizes: list[int],
    *,
    overridden: bool = False,
    max_legs: int = DEFAULT_LIVE_MAX_LEGS,
) -> list[int]:
    """Keep live tickets at ``max_legs`` unless the operator set a longer size."""

    if overridden:
        return list(sizes)
    capped = [size for size in sizes if size <= max_legs]
    return capped or [max_legs]


def live_quarter_market(stat: str) -> bool:
    """True for a quarter market that a live card does not carry."""

    return str(stat or "").strip().lower() in LIVE_QUARTER_MARKETS


def live_market_allowed(
    stat: str,
    *,
    paper: bool,
    allow_q4_receptions: bool = False,
) -> bool:
    """False when a card may not carry this market.

    Quarter props are banned on paper cards and on live cards. ``paper``,
    ``allow_q4_receptions``, and ``--allow-live-quarter`` do not restore them.
    """

    del paper, allow_q4_receptions
    if is_banned_quarter_prop(stat):
        return False
    return str(stat or "").strip().lower() not in LIVE_EXCLUDED_MARKETS


def displayed_leg_odds(leg: EvaluatedLeg) -> int | None:
    """The American price shown for this leg, or ``None`` when the cell is empty."""

    odds = _side_price(leg)
    if odds is None:
        odds = leg.line.leg_odds
    if odds is None:
        return None
    try:
        number = int(odds)
    except (TypeError, ValueError):
        return None
    if number == 0 or -100 < number < 100:
        return None
    return number


def _heavier_than_juice_cap(odds: int, max_juice: int) -> bool:
    """True when ``odds`` costs the bettor more than ``max_juice``."""

    return american_to_implied(odds) > american_to_implied(max_juice) + 1e-12


def live_juice_allowed(
    leg: EvaluatedLeg,
    *,
    max_juice: int = DEFAULT_MAX_LIVE_JUICE,
    margin: float = DEFAULT_LIVE_JUICE_MARGIN,
) -> bool:
    """True when the live price is inside the vig cap, or the model clears it.

    A missing price is not a juice reject. The pre-lock gate handles that.
    A heavy price stays only when ``model_p - break-even`` is above ``margin``.
    """

    odds = displayed_leg_odds(leg)
    if odds is None or not _heavier_than_juice_cap(odds, max_juice):
        return True
    if leg.model_p is None:
        return False
    edge = float(leg.model_p) - american_to_implied(odds)
    return edge > margin


def filter_live_card_legs(
    legs: list[EvaluatedLeg],
    *,
    allow_quarter: bool = False,
    allow_q4_receptions: bool = False,
    max_juice: int = DEFAULT_MAX_LIVE_JUICE,
    margin: float = DEFAULT_LIVE_JUICE_MARGIN,
) -> tuple[list[EvaluatedLeg], list[tuple[EvaluatedLeg, str]]]:
    """Drop live quarter markets and heavy-juice legs. Paper cards skip this.

    Quarter props stay dropped. ``allow_quarter`` and ``allow_q4_receptions``
    do not restore them.
    """

    del allow_quarter, allow_q4_receptions
    kept: list[EvaluatedLeg] = []
    dropped: list[tuple[EvaluatedLeg, str]] = []
    for leg in legs:
        if is_banned_quarter_prop(leg.line.stat_type):
            dropped.append((leg, "banned-quarter"))
            continue
        if not live_juice_allowed(leg, max_juice=max_juice, margin=margin):
            dropped.append((leg, "live-juice"))
            continue
        kept.append(leg)
    return kept, dropped


def live_odds_gaps(tickets: list[list[EvaluatedLeg]]) -> list[str]:
    """Live legs that have no displayed American price."""

    notes: list[str] = []
    for ticket in tickets:
        for leg in ticket:
            if displayed_leg_odds(leg) is not None:
                continue
            entity = leg.line.player_key or leg.line.player_name
            notes.append(
                "LIVE_ODDS_REQUIRED "
                f"{entity} {leg.line.stat_type} {leg.line.side} {leg.line.line}"
            )
    return notes


def _side_price(leg: EvaluatedLeg) -> int | None:
    """The posted two-way price for this leg's side, or ``None``."""

    if leg.line.side in MORE_SIDES:
        return leg.line.book_over
    if leg.line.side in LESS_SIDES:
        return leg.line.book_under
    return None


def _leg_decimal(leg: EvaluatedLeg) -> float | None:
    """Single-leg decimal estimate for the odds-window screen.

    Never ``1 / fair_p``: a model probability is not a price. Use the typed
    single-leg price, a contract mid, or the posted two-way book price for the
    leg's side (A-05).
    """

    if leg.line.leg_odds is not None:
        try:
            return american_to_decimal(int(leg.line.leg_odds))
        except ValueError:
            return None
    price = leg.line.contract_price
    if price is not None and 0.0 < price < 1.0:
        return 1.0 / price
    side_price = _side_price(leg)
    if side_price is not None:
        try:
            return american_to_decimal(int(side_price))
        except ValueError:
            return None
    return None


def _any_same_game(legs: list[EvaluatedLeg]) -> bool:
    """True when two legs share a game (their team/opp pairs overlap)."""

    games = [
        {leg.line.team, leg.line.opponent}
        for leg in legs
        if leg.line.team and leg.line.opponent
    ]
    for index, left in enumerate(games):
        for right in games[index + 1 :]:
            if left & right:
                return True
    return False


def estimate_multiplier(legs: list[EvaluatedLeg]) -> tuple[float | None, str, bool]:
    """Estimate a combo decimal from typed prices.

    Returns ``(multiplier, source, unconfirmed)``. ``source`` is ``row``,
    ``slip_odds``, ``leg_odds_naive``, ``contract_product``, ``conflict`` or
    ``none``.

    A product of independent single-leg prices is the real payout, so a
    cross-game combo is confirmed; a same-game combo (an SGP) pays less than the
    product, so it stays unconfirmed until the operator types the in-app price.
    """

    row_ms = sorted(
        {leg.line.displayed_multiplier for leg in legs if leg.line.displayed_multiplier is not None}
    )
    if len(row_ms) > 1:
        return None, "conflict", False
    if row_ms:
        return float(row_ms[0]), "row", False
    slip_odds = [leg.line.slip_odds for leg in legs]
    if all(value is not None for value in slip_odds):
        distinct = sorted({int(value) for value in slip_odds if value is not None})
        if len(distinct) == 1:
            return american_to_decimal(distinct[0]), "slip_odds", False
        return None, "conflict", False
    if any(value is not None for value in slip_odds):
        return None, "conflict", False
    decimals: list[float] = []
    for leg in legs:
        decimal = _leg_decimal(leg)
        if decimal is None:
            return None, "none", False
        decimals.append(decimal)
    product = 1.0
    for decimal in decimals:
        product *= decimal
    if all(leg.line.contract_price is not None for leg in legs):
        return product, "contract_product", True
    same_game = _any_same_game(legs)
    return product, "leg_odds_naive", same_game


def _over_market_cap(
    combo: tuple[EvaluatedLeg, ...],
    max_legs_per_market: int | None,
) -> bool:
    """True when one ``stat_type`` appears more than ``max_legs_per_market`` times.

    ``None`` or any int below 1 is no cap. Count the stored ``stat_type`` string.
    """

    if max_legs_per_market is None or max_legs_per_market < 1:
        return False
    counts: dict[str, int] = {}
    for leg in combo:
        stat = leg.line.stat_type
        counts[stat] = counts.get(stat, 0) + 1
        if counts[stat] > max_legs_per_market:
            return True
    return False


def _in_window(
    multiplier: float,
    min_odds: int | None,
    max_odds: int | None,
) -> bool:
    if min_odds is not None and max_odds is not None:
        if american_to_decimal(min_odds) > american_to_decimal(max_odds) + 1e-12:
            raise ValueError("--min-odds is longer than --max-odds")
    if min_odds is not None and multiplier + 1e-12 < american_to_decimal(min_odds):
        return False
    if max_odds is not None and multiplier > american_to_decimal(max_odds) + 1e-12:
        return False
    return True


#: Score for a leg that carries no model P, so it ranks below any modeled leg.
_NO_MODEL_SCORE = -2.0


def _score(
    legs: list[EvaluatedLeg] | tuple[EvaluatedLeg, ...],
    environment: Environment | None,
) -> tuple[float, float, float]:
    """Rank a leg or a combo: ``(modeled_edge, side_aware_itt, fair_total)``.

    The primary key is the modeled edge (``model P - market implied P``), never
    ``sum(fair_p)``, which alone prefers every Over. The implied-team-total
    tie-break counts an Over positively in a high-total game and an Under
    positively in a low-total game, so a shootout does not lift an Under (A-05).
    """

    edges = [leg.prop_edge for leg in legs if leg.prop_edge is not None]
    primary = sum(edges) / len(edges) if edges else _NO_MODEL_SCORE
    itt_total = 0.0
    have_itt = False
    for leg in legs:
        row = env_for(environment, leg.line.team, leg.line.opponent)
        if row is not None and row.implied_total is not None:
            direction = -1.0 if leg.line.side in LESS_SIDES else 1.0
            itt_total += direction * row.implied_total
            have_itt = True
    fair_total = sum(leg.fair_p for leg in legs)
    return (primary, itt_total if have_itt else 0.0, fair_total)


def _select_disjoint(scored: list, limit: int, blocked: set[tuple[str, str, str]]) -> list:
    """Pick up to ``limit`` combos that share no leg with each other or ``blocked``.

    ``scored`` is best-first. A one-ticket greedy pack can hide a fuller card,
    so a short pack retries after it drops the current first combo.
    """

    def pack(rows: list) -> list:
        picked: list = []
        used = set(blocked)
        seen: set[frozenset[tuple[str, str, str]]] = set()
        for _score_value, _multiplier, combo in rows:
            keys = {_leg_key(leg) for leg in combo}
            signature = frozenset(keys)
            if signature in seen or keys & used:
                continue
            picked.append(combo)
            seen.add(signature)
            used |= keys
            if len(picked) >= limit:
                break
        return picked

    best = pack(scored)
    if len(best) >= limit:
        return best
    for start in range(1, min(len(scored), 24)):
        trial = pack(scored[start:])
        if len(trial) > len(best):
            best = trial
        if len(best) >= limit:
            break
    return best


def _high_receiving_barred(leg: EvaluatedLeg, allow_high_receiving: bool) -> bool:
    if allow_high_receiving:
        return False
    if (leg.line.stat_type or "").strip().lower() != "rec_yds":
        return False
    return leg.line.line >= 50


def bench_blowout_q4_blocked(
    leg: EvaluatedLeg,
    environment: Environment | None,
    *,
    allow: bool = False,
) -> bool:
    """True when a ``rush_yds_q4`` over is on a team at ``spread <= -8``.

    The tag is ``BENCH_BLOWOUT_RISK``. It follows the team spread, so every
    over on that team is blocked. An under stays. ``allow`` is the override.
    """

    if allow:
        return False
    stat = (leg.line.stat_type or "").strip().lower()
    if stat != "rush_yds_q4":
        return False
    if leg.line.side not in MORE_SIDES:
        return False
    row = env_for(environment, leg.line.team, leg.line.opponent)
    if row is None or row.spread is None:
        return False
    return float(row.spread) <= -8.0


def q4_reception_direction_blocked(
    leg: EvaluatedLeg,
    environment: Environment | None,
) -> bool:
    """True when a ``receptions_q4`` leg fails the week-11 direction gate.

    The under is off on a ``TRAIL_BLOWOUT`` team (``spread >= 7.0``). The
    over is off on a ``COMPETITIVE_LEAD`` or ``BENCH_BLOWOUT_RISK`` team
    (``spread <= -3.0``). The team spread comes from the environment row. A
    missing row or a missing spread leaves the leg eligible.
    """

    stat = (leg.line.stat_type or "").strip().lower()
    if stat != "receptions_q4":
        return False
    row = env_for(environment, leg.line.team, leg.line.opponent)
    spread = row.spread if row is not None else None
    if leg.line.side in LESS_SIDES:
        return q4_receptions_under_blocked(spread)
    if leg.line.side in MORE_SIDES:
        return q4_receptions_over_blocked(spread)
    return False


def _compose_pool(
    live: list[EvaluatedLeg],
    markets: list[str] | None,
    environment: Environment | None,
    allow_high_receiving: bool,
    allow_bench_blowout: bool = False,
    drops: FilterDrops | None = None,
) -> list[EvaluatedLeg]:
    """The legs this call may use: the market filter, the env bar, the rec bar."""

    market_set = set(markets) if markets else None
    skip_games = bool(market_set) and market_set.isdisjoint(GAME_STATS)
    pool: list[EvaluatedLeg] = []
    for leg in live:
        if is_banned_quarter_prop(leg.line.stat_type):
            continue
        if market_set is not None and leg.line.stat_type not in market_set:
            continue
        if skip_games and leg.line.stat_type in GAME_STATS:
            continue
        if not first_td_available(environment, leg):
            continue
        if _high_receiving_barred(leg, allow_high_receiving):
            continue
        if bench_blowout_q4_blocked(
            leg, environment, allow=allow_bench_blowout
        ):
            if drops is not None:
                drops.bench_blowout_q4 += 1
            continue
        if q4_reception_direction_blocked(leg, environment):
            if drops is not None:
                drops.q4_direction += 1
            continue
        pool.append(leg)
    return pool


def _combo_is_legal(combo, size: int, max_legs_per_market: int | None) -> bool:
    """Distinct props, distinct games, no same-game first-TD pair, under the cap."""

    if len({_leg_key(leg) for leg in combo}) < size:
        return False
    if len({_game_key(leg) for leg in combo}) < size:
        return False
    first_tds = [leg for leg in combo if is_first_td(leg.line.stat_type)]
    if len(first_tds) > 1 and len({_game_key(leg) for leg in first_tds}) < len(
        first_tds
    ):
        return False
    return not _over_market_cap(combo, max_legs_per_market)


def _as_quarter_dict(leg: EvaluatedLeg) -> dict[str, str]:
    return {
        "player_key": leg.line.player_key or leg.line.player_name,
        "market": leg.line.stat_type,
    }


def _has_redundant_quarter_pair(
    combo: tuple[EvaluatedLeg, ...] | list[EvaluatedLeg],
) -> bool:
    legs = list(combo)
    for index, left in enumerate(legs):
        for right in legs[index + 1 :]:
            if redundant_quarter_pair(_as_quarter_dict(left), _as_quarter_dict(right)):
                return True
    return False


def _below_ev_floor(
    combo: tuple[EvaluatedLeg, ...] | list[EvaluatedLeg],
    min_edge: float,
) -> bool:
    edges = [leg.prop_edge for leg in combo if leg.prop_edge is not None]
    if not edges:
        return False
    return min(edges) < min_edge


def _scored_combos(
    candidate_pool: list[EvaluatedLeg],
    size: int,
    environment: Environment | None,
    min_odds: int | None,
    max_odds: int | None,
    max_legs_per_market: int | None,
    min_edge: float | None = None,
    drops: FilterDrops | None = None,
) -> list[tuple[tuple[float, float, float], float, tuple[EvaluatedLeg, ...]]]:
    """Every legal, priced, in-window combo at one size, best first."""

    scored: list[
        tuple[tuple[float, float, float], float, tuple[EvaluatedLeg, ...]]
    ] = []
    for combo in combinations(candidate_pool, size):
        if _has_redundant_quarter_pair(combo):
            if drops is not None:
                drops.correlation_cap += 1
            continue
        if not _combo_is_legal(combo, size, max_legs_per_market):
            continue
        if min_edge is not None and _below_ev_floor(combo, min_edge):
            if drops is not None:
                drops.ev_floor += 1
            continue
        multiplier, _source, _unconfirmed = estimate_multiplier(list(combo))
        if multiplier is None or multiplier <= 1.0:
            continue
        if not _in_window(multiplier, min_odds, max_odds):
            continue
        scored.append((_score(list(combo), environment), multiplier, combo))
    scored.sort(
        key=lambda item: (
            -item[0][0],
            -item[0][1],
            -item[0][2],
            item[1],
        )
    )
    return scored


def compose_tickets(
    live: list[EvaluatedLeg],
    *,
    n_tickets: int,
    sizes: list[int],
    min_odds: int | None,
    max_odds: int | None,
    markets: list[str] | None,
    environment: Environment | None,
    max_legs_per_market: int | None = None,
    allow_high_receiving: bool = False,
    max_leg_reuse: int = MAX_TICKETS_PER_PROP,
    allow_bench_blowout: bool = False,
    min_edge: float | None = None,
    drops: FilterDrops | None = None,
    max_tickets_per_leg: int | None = None,
) -> list[list[EvaluatedLeg]]:
    """Pick up to ``n_tickets`` diversified tickets from ``live``.

    A player prop may sit on at most one multi-leg ticket. A 1-leg ticket may
    repeat a prop that is already on that one multi-leg ticket, and it may not
    repeat the prop on a second single. ``max_leg_reuse`` is the hard cap for
    one player and market across the card. The default is 2. Each ticket uses
    distinct games. Same-game first-TD pairs never rank. When
    ``max_legs_per_market`` is an int >= 1, a combo where one ``stat_type``
    appears more than that many times is skipped. ``None`` or ``0`` is no cap.
    A requested leg count above 4 raises: no 5-leg or longer ticket ranks.
    The odds window uses the best typed estimate (row M → slip_odds → leg_odds
    / fair product). A ``first_td`` leg whose env row says the game has no
    first-touchdown prop is skipped. A receiving line at 50 or higher is
    skipped unless ``allow_high_receiving`` is set. A ``rush_yds_q4`` over on
    a team at ``spread <= -8`` is skipped unless ``allow_bench_blowout`` is set.
    A ``receptions_q4`` under on a trail-blowout team and a ``receptions_q4``
    over on a team at ``spread <= -3`` are skipped with no override.
    ``max_tickets_per_leg`` caps one ``(entity, market, side, line)`` across
    the card. ``None`` leaves that cap off. The CLI default is 1.
    """

    if n_tickets < 1:
        raise ValueError("n_tickets must be at least 1")
    if max_leg_reuse < 1:
        raise ValueError("max_leg_reuse must be at least 1")
    if max_tickets_per_leg is not None and max_tickets_per_leg < 1:
        raise ValueError("max_tickets_per_leg must be at least 1")
    pool = _compose_pool(
        live,
        markets,
        environment,
        allow_high_receiving,
        allow_bench_blowout,
        drops,
    )
    if not pool:
        return []
    ordered = sorted(pool, key=lambda leg: _score([leg], environment), reverse=True)
    candidate_pool = ordered[:COMPOSE_POOL]
    tickets: list[list[EvaluatedLeg]] = []
    chosen: set[frozenset[tuple[str, str, str]]] = set()
    multi_keys: set[tuple[str, str, str]] = set()
    single_keys: set[tuple[str, str, str]] = set()
    prop_counts: dict[tuple[str, str, str], int] = {}
    quarter_units: dict[tuple[str, str, str], float] = {}
    quarter_markets: dict[str, float] = {}
    line_counts: dict[tuple[str, str, str, str], int] = {}
    for size in sizes:
        if len(tickets) >= n_tickets:
            break
        if size < 1:
            raise ValueError("leg count must be >= 1")
        if size > MAX_LEGS:
            raise ValueError(f"a ticket may carry at most {MAX_LEGS} legs")
        scored = _scored_combos(
            candidate_pool,
            size,
            environment,
            min_odds,
            max_odds,
            max_legs_per_market,
            min_edge,
            drops,
        )
        # Multi-leg keys are banned across every size. A 1-leg ticket may
        # share a key with one multi-leg ticket, not with another single.
        # The card cap is ``max_leg_reuse`` (default 2), and 30% for a quarter prop.
        # A line-cap miss rejects that exact line only. Another line for the
        # same player, market, and side stays eligible.
        rejected: set[frozenset[tuple[str, str, str]]] = set()
        rejected_lines: set[frozenset[tuple[str, str, str, str]]] = set()
        while len(tickets) < n_tickets:
            room = n_tickets - len(tickets)
            blocked = single_keys if size <= 1 else multi_keys
            available = [
                item
                for item in scored
                if frozenset(_leg_key(leg) for leg in item[2]) not in rejected
                and _line_signature(item[2]) not in rejected_lines
            ]
            picked = _select_disjoint(available, room, blocked)
            if not picked:
                break
            accepted = 0
            for combo in picked:
                if len(tickets) >= n_tickets:
                    break
                keys = {_leg_key(leg) for leg in combo}
                signature = frozenset(keys)
                if signature in chosen or signature in rejected:
                    continue
                if any(
                    is_strict_subset(combo, existing) or is_strict_subset(existing, combo)
                    for existing in tickets
                ):
                    if drops is not None:
                        drops.exposure_cap += 1
                    rejected_lines.add(_line_signature(combo))
                    continue
                if not _within_card_caps(
                    prop_counts,
                    quarter_units,
                    combo,
                    n_tickets,
                    max_leg_reuse,
                    quarter_markets,
                ):
                    if drops is not None:
                        drops.exposure_cap += 1
                    rejected.add(signature)
                    continue
                if max_tickets_per_leg is not None and _over_shared_leg_cap(
                    combo, line_counts, max_tickets_per_leg
                ):
                    if drops is not None:
                        drops.exposure_cap += 1
                    rejected_lines.add(_line_signature(combo))
                    continue
                tickets.append(list(combo))
                chosen.add(signature)
                _note_card_caps(prop_counts, quarter_units, combo, quarter_markets)
                for leg in combo:
                    key = _leg_line_key(leg)
                    line_counts[key] = line_counts.get(key, 0) + 1
                if size <= 1:
                    single_keys |= keys
                else:
                    multi_keys |= keys
                accepted += 1
            if accepted == 0:
                newly_rejected = any(
                    frozenset(_leg_key(leg) for leg in combo) in rejected
                    or _line_signature(combo) in rejected_lines
                    for combo in picked
                )
                if not newly_rejected:
                    break
    return tickets


def player_stat_ticket_counts(tickets: list[list[EvaluatedLeg]]) -> dict[tuple[str, str], int]:
    """Count tickets that carry each ``(player, stat_type)`` pair.

    Same player on yards + ATD is two keys. A player appearing twice on one
    ticket still counts as one ticket for that pair.
    """

    counts: dict[tuple[str, str], int] = {}
    for ticket in tickets:
        seen: set[tuple[str, str]] = set()
        for leg in ticket:
            player = (leg.line.player_key or leg.line.player_name).strip()
            if not player:
                continue
            key = (player, leg.line.stat_type)
            if key in seen:
                continue
            seen.add(key)
            counts[key] = counts.get(key, 0) + 1
    return counts


def multi_leg_duplicates(tickets: list[list[EvaluatedLeg]]) -> list[str]:
    """Player props that sit on two multi-leg tickets.

    A 1-leg ticket is ignored. The same prop on two parlays or two SGPs is
    a duplicate. Different markets are different props.
    """

    seen: dict[tuple[str, str, str], int] = {}
    found: list[str] = []
    for index, ticket in enumerate(tickets, start=1):
        if len(ticket) < 2:
            continue
        for leg in ticket:
            key = _leg_key(leg)
            prior = seen.get(key)
            if prior is None:
                seen[key] = index
                continue
            player, stat, side = key
            found.append(f"{player} {stat} {side} on ticket {prior} and ticket {index}")
    return found


def concentration_warnings(tickets: list[list[EvaluatedLeg]]) -> list[str]:
    """Warn when the same player appears on two tickets in the same ``stat_type``.

    Yards + ATD on one player is not the same family. Warning only.
    """

    seen: dict[tuple[str, str], str] = {}
    warnings: list[str] = []
    emitted: set[tuple[str, str]] = set()
    for index, ticket in enumerate(tickets, start=1):
        ticket_keys: set[tuple[str, str]] = set()
        for leg in ticket:
            player = (leg.line.player_key or leg.line.player_name).strip()
            if not player:
                continue
            ticket_keys.add((player, leg.line.stat_type))
        for key in ticket_keys:
            prior = seen.get(key)
            if prior is not None and key not in emitted:
                player, stat = key
                warnings.append(
                    f"same-family concentration: {player} {stat} appears on "
                    f"ticket {prior} and ticket {index}"
                )
                emitted.add(key)
            else:
                seen.setdefault(key, str(index))
    return warnings


def redundant_quarter_pair(left: dict, right: dict) -> bool:
    """True when one player has receptions and receiving yards in one quarter.

    Catching a pass and gaining at least one yard are nearly the same event
    at a 0.5 line. Distinct players stay eligible. A different quarter stays
    eligible. A rush or pass stat in that quarter stays eligible.
    """

    player = str(left.get("player_key") or "")
    if not player or player != str(right.get("player_key") or ""):
        return False
    parsed = []
    for leg in (left, right):
        match = _QUARTER_STAT.match(str(leg.get("market") or ""))
        if match is None:
            return False
        parsed.append(match)
    if parsed[0].group("quarter") != parsed[1].group("quarter"):
        return False
    return {parsed[0].group("family"), parsed[1].group("family")} == _COLLINEAR_FAMILIES


def _pair_rho_values(corr) -> list[float]:
    import numpy as np

    matrix = np.asarray(corr, dtype=float)
    if matrix.ndim != 2 or matrix.shape[0] < 2 or matrix.shape[0] != matrix.shape[1]:
        return []
    values: list[float] = []
    width = matrix.shape[0]
    for i in range(width):
        for j in range(i + 1, width):
            value = float(matrix[i, j])
            if math.isfinite(value):
                values.append(value)
    return values


def _max_pair_rho(corr) -> float:
    values = _pair_rho_values(corr)
    if not values:
        return 0.0
    return max(values)


def _min_pair_rho(corr) -> float:
    values = _pair_rho_values(corr)
    if not values:
        return 0.0
    return min(values)


def _taxed_decimal(prices: list[int], corr, naive_decimal: float) -> tuple[float, bool]:
    """Book SGP decimal for a naive product when correlation is positive.

    ``P_book = P_indep_vigged + 0.55 * (P_copula_vigged - P_indep_vigged)``.
    The vigged marginal is ``1 / decimal`` of each American price. The tax
    applies only when the largest pair rho is above 0.15 and the vigged
    copula is above the vigged independent product.
    """

    from ceminiparlays.copula import exact_joint

    if _max_pair_rho(corr) <= SGP_TAX_RHO:
        return naive_decimal, False
    vigged: list[float] = []
    p_indep_vig = 1.0
    for price in prices:
        implied = 1.0 / american_to_decimal(int(price))
        vigged.append(implied)
        p_indep_vig *= implied
    p_copula_vig = float(exact_joint(vigged, corr, "gaussian"))
    if not math.isfinite(p_copula_vig) or p_copula_vig <= p_indep_vig:
        return naive_decimal, False
    p_book = p_indep_vig + SGP_TAX_WEIGHT * (p_copula_vig - p_indep_vig)
    if not math.isfinite(p_book) or p_book <= 0.0:
        return naive_decimal, False
    return 1.0 / p_book, True


def joint_ticket(marginals: list[float], prices: list[int], corr) -> dict[str, object]:
    """Gaussian joint and Student-t (``df=5``) joint versus the leg prices.

    ``joint_p`` stays the Gaussian joint. When any pair rho is negative, the
    joint used for EV is ``min(p_gaussian, p_t)``. At rho 0 the Gaussian
    number stays in place. ``t_copula_joint_p`` is always reported. The SGP
    tax still uses the Gaussian copula on vigged marginals.
    ``unconfirmed`` stays true. This is not a bet and it does not add a stake.
    """

    from ceminiparlays.copula import exact_joint

    if len(marginals) != len(prices):
        raise ValueError("marginals and prices must have the same length")
    if len(marginals) < 2:
        raise ValueError("a joint needs at least two legs")
    clean = list(marginals)
    p_gaussian = float(exact_joint(clean, corr, "gaussian"))
    p_t = float(exact_joint(clean, corr, "t", df=5))
    p_joint = p_gaussian
    if _min_pair_rho(corr) < 0.0:
        p_joint = min(p_gaussian, p_t)
    p_indep = 1.0
    decimal = 1.0
    clean_prices = [int(price) for price in prices]
    for prob, price in zip(marginals, clean_prices, strict=True):
        p_indep *= float(prob)
        decimal *= american_to_decimal(price)
    naive_ev = p_joint * decimal - 1.0
    taxed_decimal, taxed = _taxed_decimal(clean_prices, corr, decimal)
    return {
        "joint_p": p_joint,
        "gaussian_joint_p": p_gaussian,
        "t_copula_joint_p": p_t,
        "indep_p": p_indep,
        "decimal": decimal,
        "decimal_sgp": taxed_decimal,
        "joint_ev": naive_ev,
        "naive_joint_ev": naive_ev,
        "tax_adjusted_sgp_ev": p_joint * taxed_decimal - 1.0,
        "sgp_tax_applied": taxed,
        "correlation_alpha": p_joint - p_indep,
        "price_source": "leg_odds_naive",
        "unconfirmed": True,
    }


def _group_priced_legs(legs: list[dict]) -> dict[frozenset[str], list[dict]]:
    """One bucket per game. A leg with no team, no price, or no model is out."""

    grouped: dict[frozenset[str], list[dict]] = {}
    for leg in legs:
        team = str(leg.get("team") or "")
        opp = str(leg.get("opp") or "")
        if not team or not opp:
            continue
        try:
            price = int(float(leg.get("price") or ""))
            prob = float(leg.get("model_p") or "")
        except (TypeError, ValueError):
            continue
        if price == 0 or not math.isfinite(prob):
            continue
        grouped.setdefault(frozenset({team, opp}), []).append(leg)
    return grouped


def _same_game_combos(ordered: list[dict]) -> list[tuple[dict, ...]]:
    """Every pair, plus the triples that share one player."""

    combos: list[tuple[dict, ...]] = list(combinations(ordered, 2))
    by_player: dict[str, list[dict]] = {}
    for leg in ordered:
        by_player.setdefault(str(leg.get("player_key") or ""), []).append(leg)
    for player, rows in by_player.items():
        if not player or len(rows) < 3:
            continue
        combos.extend(combinations(rows, 3))
    return combos


def _same_game_ticket(combo: tuple[dict, ...], regime: str) -> dict | None:
    """A priced same-game ticket, or None when the combo cannot be priced."""

    from ceminiparlays.correlation import (
        LegRef,
        UnmodeledCorrelationError,
        correlation_matrix,
    )

    identity = {(str(leg.get("player_key")), str(leg.get("market"))) for leg in combo}
    if len(identity) < len(combo):
        return None
    if any(
        redundant_quarter_pair(left, right)
        for left, right in combinations(combo, 2)
    ):
        return None
    refs = [
        LegRef(
            player_key=str(leg.get("player_key") or ""),
            team=str(leg.get("team") or ""),
            opponent=str(leg.get("opp") or ""),
            stat_type=str(leg.get("market") or ""),
            side=str(leg.get("side") or ""),
        )
        for leg in combo
    ]
    try:
        corr = correlation_matrix(refs, regime=regime)
    except UnmodeledCorrelationError:
        return None
    try:
        ticket = joint_ticket(
            [float(leg["model_p"]) for leg in combo],
            [int(float(leg["price"])) for leg in combo],
            corr,
        )
    except (TypeError, ValueError):
        return None
    ticket["legs"] = list(combo)
    ticket["n_legs"] = len(combo)
    return ticket


def rank_same_game(legs: list[dict], *, regime: str = "neutral") -> list[dict]:
    """Price same-game pairs and same-player triples.

    Cross-game combos stay on ``compose_tickets``. A pair with no regime
    prior is skipped. Three-leg tickets are same-player only, because
    cross-player rho was not estimated. A same-player receptions prop and
    receiving-yards prop in one quarter are skipped. Sort is the
    tax-adjusted SGP EV.
    """

    priced: list[dict] = []
    for game_legs in _group_priced_legs(legs).values():
        ordered = sorted(
            game_legs,
            key=lambda item: (
                str(item.get("player_key")),
                str(item.get("market")),
                str(item.get("side")),
            ),
        )
        for combo in _same_game_combos(ordered):
            ticket = _same_game_ticket(combo, regime)
            if ticket is not None:
                priced.append(ticket)
    priced.sort(
        key=lambda item: (
            -float(item["tax_adjusted_sgp_ev"]),
            str(item["legs"][0].get("player_key")),
            str(item["legs"][0].get("market")),
        )
    )
    return priced


#: Fill-in ticket CSV columns (a legal lines file for ``rank``).
TICKET_FIELDS = [
    "ticket_id",
    "slate_id",
    "platform",
    "player_name",
    "player_key",
    "team",
    "opp",
    "stat_type",
    "line",
    "side",
    "book_over",
    "book_under",
    "leg_odds",
    "slip_odds",
    "slip_multiplier",
    "contract_price",
    "fair_p",
    "injury_status",
]
#: Canonical card side. The saved card uses over/under, never more/less.
def canonical_card_side(side: str) -> str:
    token = str(side or "").strip().lower()
    if token in {"more", "over", "higher", "o", "yes"}:
        return "over"
    if token in {"less", "under", "lower", "u", "no"}:
        return "under"
    return token


def ticket_model_probability(values: list[float | None]) -> float | None:
    """Joint model probability for a ticket, or None when a leg has no model."""

    if not values or any(value is None for value in values):
        return None
    joint = 1.0
    for value in values:
        joint *= float(value)  # type: ignore[arg-type]
    return joint


#: Canonical dated card schema. ``market`` replaces ``stat_type`` and the side
#: is ``over``/``under``. ``ticket_model_prob`` repeats the ticket joint.
CANONICAL_CARD_FIELDS = [
    "ticket_id",
    "slate_id",
    "platform",
    "player_name",
    "player_key",
    "team",
    "opp",
    "market",
    "line",
    "side",
    "book_over",
    "book_under",
    "leg_odds",
    "slip_odds",
    "slip_multiplier",
    "contract_price",
    "fair_p",
    "injury_status",
    "displayed_odds",
    "model_prob",
    "ticket_model_prob",
    "tier",
    "paper",
]
#: Dated pre-lock card. Per-ticket CSVs stay on ``TICKET_FIELDS``.
PRELOCK_CARD_FIELDS = CANONICAL_CARD_FIELDS


def resolve_slate_date(explicit: str | None, *paths: Path | None) -> str:
    """Use the typed date, else the last ``YYYY-MM-DD`` in a path name."""

    if explicit:
        text = str(explicit).strip()
        if text:
            return text
    for path in paths:
        if path is None:
            continue
        found = _SLATE_DATE.findall(str(path))
        if found:
            return found[-1]
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def write_dated_card_files(
    out_dir: Path,
    slate_date: str,
    tickets: list[list[EvaluatedLeg]],
    markdown: str,
    platform: str,
    *,
    paper: bool = False,
    extra_warnings: list[str] | None = None,
    require_odds: bool = False,
) -> tuple[Path, Path]:
    """Write the dated card and its pre-lock price snapshot.

    The snapshot is ``prelock_DATE.json``. A live card with a missing price
    or model probability keeps the file and records ``PRELOCK_MISSING``.
    """

    from ceminiparlays.io import write_csv

    folder = Path(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    for ticket in tickets:
        if len(ticket) > MAX_LEGS:
            raise ValueError(
                f"a ticket may carry at most {MAX_LEGS} legs; "
                f"got {len(ticket)} (no 5+ leg SGPMAX)"
            )
    validate_no_subset_tickets(tickets)
    csv_path = folder / f"hardrock_card_{slate_date}.csv"
    md_path = folder / f"card_{slate_date}.md"
    rows: list[dict[str, object]] = []
    for index, ticket in enumerate(tickets, start=1):
        ticket_id = _composed_ticket_id(ticket, index)
        rows.extend(
            dated_ticket_rows(ticket, ticket_id, platform, paper=paper, tier="")
        )
    write_csv(csv_path, rows, PRELOCK_CARD_FIELDS)
    md_path.write_text(markdown, encoding="utf-8")
    records = prelock_records(tickets, paper=paper)
    if require_odds and any(row.get("displayed_odds") == NO_EVIDENCE for row in records):
        raise ValueError(
            "LIVE_ODDS_REQUIRED: a live leg has no displayed_odds; "
            f"prelock_{slate_date}.json was not written"
        )
    save_prelock_snapshot(
        folder / f"prelock_{slate_date}.json",
        records,
        paper=paper,
        extra_warnings=extra_warnings,
    )
    return csv_path, md_path


def sync_card_files(files: list[Path], dest_dirs: list[Path]) -> list[Path]:
    """Copy the generated card files into each sync directory."""

    copied: list[Path] = []
    for dest in dest_dirs:
        folder = Path(dest)
        folder.mkdir(parents=True, exist_ok=True)
        for src in files:
            if not Path(src).is_file():
                raise FileNotFoundError(f"card file missing for sync: {src}")
            source = Path(src)
            target = folder / source.name
            if source.resolve() == target.resolve():
                copied.append(target)
                continue
            shutil.copy2(source, target)
            copied.append(target)
    return copied


def ticket_rows(
    legs: list[EvaluatedLeg],
    ticket_id: str,
    platform: str,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for leg in legs:
        line = leg.line
        rows.append(
            {
                "ticket_id": ticket_id,
                "slate_id": line.slate_id,
                "platform": platform,
                "player_name": line.player_name,
                "player_key": line.player_key,
                "team": line.team,
                "opp": line.opponent,
                "stat_type": line.stat_type,
                "line": line.line,
                "side": line.side,
                "book_over": line.book_over if line.book_over is not None else "",
                "book_under": line.book_under if line.book_under is not None else "",
                "leg_odds": line.leg_odds if line.leg_odds is not None else "",
                "slip_odds": line.slip_odds if line.slip_odds is not None else "",
                "slip_multiplier": (
                    line.displayed_multiplier if line.displayed_multiplier is not None else ""
                ),
                "contract_price": (
                    line.contract_price if line.contract_price is not None else ""
                ),
                "fair_p": line.fair_p if line.fair_p is not None else "",
                "injury_status": line.injury_status,
            }
        )
    return rows


def dated_ticket_rows(
    legs: list[EvaluatedLeg],
    ticket_id: str,
    platform: str,
    *,
    paper: bool,
    tier: str = "",
) -> list[dict[str, object]]:
    """Ticket rows on the canonical card schema with the ticket model joint."""

    rows = ticket_rows(legs, ticket_id, platform)
    models: list[float | None] = []
    for row, leg in zip(rows, legs, strict=True):
        odds = displayed_leg_odds(leg)
        model = leg.model_p if leg.model_p is not None else leg.fair_p
        models.append(None if model is None else float(model))
        row["market"] = row.pop("stat_type")
        row["side"] = canonical_card_side(str(row.get("side") or ""))
        row["displayed_odds"] = NO_EVIDENCE if odds is None else odds
        row["model_prob"] = NO_EVIDENCE if model is None else round(float(model), 6)
        row["tier"] = tier
        row["paper"] = "true" if paper else "false"
    joint = ticket_model_probability(models)
    for row in rows:
        row["ticket_model_prob"] = "" if joint is None else round(joint, 6)
    return rows
