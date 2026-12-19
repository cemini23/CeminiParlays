"""Legal market tokens and TD helpers.

Phase 1 turns ``stat_type`` into an operator-selectable market family. The tokens
here are the only ones ``--markets`` accepts; anything else is a typo, not a
silent filter (a dropped leg is worse than a refused flag).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

#: Yardage props (the ``--auto`` default family).
YARDS_STATS = frozenset({"pass_yds", "rush_yds", "rec_yds"})
#: Discrete touchdown props. No Gaussian median; fair P needs a typed value.
TD_STATS = frozenset({"first_td", "anytime_td"})
#: Non-yard counting props that the fair model already supports.
COUNT_STATS = frozenset({"receptions", "rush_att", "pass_tds", "two_plus_td"})
#: Game markets (Odds API h2h / spreads / totals). Compose ``--auto`` skips these.
GAME_STATS = frozenset({"moneyline", "spread", "total"})

#: Full-game tokens that survived the 2026-10-17 gate and the later quarter ban.
#: Quarter props are not in this set. See canon C26.
PROMOTED_MARKETS = frozenset({"interceptions"})

#: Coin-flip quarter props. No flag, paper card, or whitelist can put them back.
_QUARTER_PROP = re.compile(
    r"quarter|(?:^|[^a-z0-9])(?:q[1-4]|[1-4]q)(?:[^a-z0-9]|$)|_q[1-4](?:[^a-z0-9]|$)",
    re.IGNORECASE,
)

LEGAL_MARKETS = frozenset(YARDS_STATS | TD_STATS | COUNT_STATS | GAME_STATS | PROMOTED_MARKETS)

#: Odds API keys and short names map onto canonical tokens.
MARKET_ALIASES = {
    "h2h": "moneyline",
    "moneyline": "moneyline",
    "spreads": "spread",
    "spread": "spread",
    "totals": "total",
    "total": "total",
    # ``pass_td`` is a spelling alias of ``pass_tds``, never its own family.
    "pass_td": "pass_tds",
}

#: Hard-coded ``--auto`` market family (ROADMAP defaults table). Yards only.
AUTO_MARKETS = ("pass_yds", "rush_yds", "rec_yds")

FIRST_TD = "first_td"
ANYTIME_TD = "anytime_td"
TWO_PLUS_TD = "two_plus_td"


def is_banned_quarter_prop(stat_type: str) -> bool:
    """True for every single-quarter or coin-flip quarter prop.

    The ban covers ``pass_yds_q4``, ``receptions_q1``, ``1Q receptions``,
    ``quarter`` rushing or receiving yards, quarter touchdowns, and any token
    that matches ``quarter``, ``1Q``–``4Q``, or ``q1``–``q4``. No caller can
    turn this off.
    """

    token = (stat_type or "").strip().lower()
    if not token:
        return False
    return _QUARTER_PROP.search(token) is not None


def canonical_stat(stat_type: str) -> str:
    """Fold a typed ``stat_type`` onto its canonical token.

    ``pass_td`` becomes ``pass_tds`` so a prior keyed on the canonical spelling
    still matches. An unknown token is returned lower-cased and stripped, never
    guessed.
    """

    token = (stat_type or "").strip().lower()
    return MARKET_ALIASES.get(token, token)


def is_two_plus_td(stat_type: str) -> bool:
    return (stat_type or "").strip().lower() == TWO_PLUS_TD


def is_first_td(stat_type: str) -> bool:
    return (stat_type or "").strip().lower() == FIRST_TD


def is_td_market(stat_type: str) -> bool:
    return (stat_type or "").strip().lower() in TD_STATS


def _tokens(value: str | Iterable[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = value.split(",")
    else:
        parts = list(value)
    out: list[str] = []
    for part in parts:
        token = str(part).strip().lower()
        if token and token not in out:
            out.append(token)
    return out


def parse_markets(value: str | Iterable[str] | None) -> list[str]:
    """Parse a comma list of ``--markets`` tokens, refusing unknown ones."""

    tokens = _tokens(value)
    canonical: list[str] = []
    banned: list[str] = []
    unknown: list[str] = []
    for token in tokens:
        mapped = MARKET_ALIASES.get(token, token)
        if is_banned_quarter_prop(token) or is_banned_quarter_prop(mapped):
            banned.append(token)
        elif mapped not in LEGAL_MARKETS:
            unknown.append(token)
        elif mapped not in canonical:
            canonical.append(mapped)
    if banned:
        raise ValueError(
            "BANNED_QUARTER_PROP: "
            f"{', '.join(banned)}. Quarter props are permanently banned."
        )
    if unknown:
        raise ValueError(
            f"unknown --markets token(s): {', '.join(unknown)}; "
            f"legal: {', '.join(sorted(LEGAL_MARKETS))}"
        )
    return canonical
