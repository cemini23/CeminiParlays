"""Market-anchored pricing: Power, Shin, and Probit de-vig, consensus, blending.

The sharp market is the anchor. A standalone DIY probability is never called
+EV against the target book's own vig. The engine de-vigs every other book on
the same line, builds a consensus fair probability, blends a shrunk DIY
probability, and rejects the known noise traps:

* wide two-way markets (over 35 cents) or fewer than two sharp references
* model-vs-market disagreement over 10 probability points
* single-leg claimed EV over 12% without verified breaking injury news
* thin-role, low-line WR/TE traps
* WR/TE overs against a confirmed backup or unproven quarterback
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from scipy.optimize import brentq
from scipy.stats import norm

from ceminiparlays.markets import canonical_stat, is_banned_quarter_prop
from ceminiparlays.names import fold_name
from ceminiparlays.odds import (
    american_to_decimal,
    american_to_implied,
    market_width_cents,
)
from ceminiparlays.payouts import normalize_platform
from ceminiparlays.roster import normalize_team

#: Sharp reference books. Circa is included where the feed carries it.
SHARP_BOOKS: frozenset[str] = frozenset(
    {"pinnacle", "circa", "fanduel", "draftkings", "betmgm"}
)
SHARP_REFERENCE_BOOKS = SHARP_BOOKS
TARGET_BOOK = "hardrock"

BOOK_ALIASES = {
    "hardrockbet": "hardrock",
    "hardrockbet_fl": "hardrock",
    "hardrock": "hardrock",
    "draftkings": "draftkings",
    "dk": "draftkings",
    "fanduel": "fanduel",
    "fd": "fanduel",
    "betmgm": "betmgm",
    "mgm": "betmgm",
    "pinnacle": "pinnacle",
    "pin": "pinnacle",
    "circa": "circa",
    "betrivers": "betrivers",
    "underdog": "underdog",
    "williamhill_us": "caesars",
    "caesars": "caesars",
    "espnbet": "espnbet",
    "betway": "betway",
    "unibet_us": "unibet",
    "unibet_eu": "unibet",
    "unibet": "unibet",
    "tipico_us": "tipico",
    "pointsbetus": "pointsbet",
    "betonlineag": "betonline",
    "bookmaker": "bookmaker",
    "lowvig": "lowvig",
    "bovada": "bovada",
    "betparx": "betparx",
    "fliff": "fliff",
    "mybookieag": "mybookie",
    "betus": "betus",
}

#: The Odds API market keys requested for the multi-book full-game feed.
FULL_GAME_PROP_MARKETS: tuple[str, ...] = (
    "player_pass_yds",
    "player_rush_yds",
    "player_reception_yds",
    "player_receptions",
    "player_anytime_td",
)
ALTERNATE_PROP_MARKETS: tuple[str, ...] = tuple(
    f"{market}_alternate" for market in FULL_GAME_PROP_MARKETS
)
MULTI_BOOK_MARKETS: tuple[str, ...] = FULL_GAME_PROP_MARKETS + ALTERNATE_PROP_MARKETS
MULTI_BOOK_REGIONS = "us,us2,eu,uk"
MULTI_BOOK_BOOKMAKERS: tuple[str, ...] = (
    "pinnacle",
    "circa",
    "fanduel",
    "draftkings",
    "betmgm",
    "betrivers",
    "williamhill_us",
    "caesars",
    "hardrockbet",
    "hardrockbet_fl",
)

MARKET_TO_STAT = {
    "player_pass_yds": "pass_yds",
    "player_rush_yds": "rush_yds",
    "player_reception_yds": "rec_yds",
    "player_receptions": "receptions",
    "player_anytime_td": "anytime_td",
}
ALLOWED_STATS = frozenset(MARKET_TO_STAT.values())

#: Hard release gate. It stays true until out-of-sample Brier <= market no-vig
#: Brier and simulated ROI is positive.
PAPER_ONLY_GATE = True

#: Default blend weight on the sharp consensus. Walk-forward tuning may move
#: it, but it starts at 0.85.
DEFAULT_BLEND_WEIGHT = 0.85
#: Pure top-down weight when at least this many books quote and Hard Rock is
#: off the consensus line.
OFF_MARKET_TOP_DOWN_BOOKS = 3
#: Hard filters.
MAX_MARKET_WIDTH_CENTS = 35
MIN_SHARP_BOOKS = 2
#: Pure top-down mode: no DIY blend. It requires 3 sharp books and 30c width.
TOP_DOWN_MIN_BOOKS = 3
TOP_DOWN_MAX_WIDTH_CENTS = 30
TOP_DOWN_MIN_BOOST_EV = 0.08
TOP_DOWN_MIN_ARB_EV = 0.03
MAX_DISAGREEMENT = 0.10
MAX_SINGLE_LEG_EV = 0.12
THIN_REC_YDS_LINE = 15.5
THIN_RECEPTIONS_LINE = 1.5
SCHEME_MAX_SHIFT = 0.02
SCHEME_MIN_SHIFT = 0.01

MORE_SIDES = {"more", "over", "higher", "o", "yes"}
LESS_SIDES = {"less", "under", "lower", "u", "no"}


class ProbitQuote(ValueError):
    """Kept for API compatibility; probit de-vig is implemented in this module."""


@dataclass(frozen=True)
class DevigResult:
    p_over: float
    p_under: float
    method: str
    k_exponent: float = 1.0
    z_insider: float = 0.0
    probit_shift: float = 0.0
    market_width_cents: int = 0
    hold_pct: float = 0.0


@dataclass(frozen=True)
class BookQuote:
    """One book's two-way (or one-way) quote at one line."""

    book: str
    odds_over: int | None
    odds_under: int | None
    line: float | None = None
    is_sharp: bool | None = None
    is_target: bool | None = None
    player: str = ""
    market: str = ""
    alternate: bool = False

    def two_way(self) -> bool:
        return self.odds_over is not None and self.odds_under is not None


@dataclass(frozen=True)
class PropQuote:
    """One book's player-prop quote ingested from The Odds API payload."""

    event_id: str
    player_name: str
    player_key: str
    market: str
    line: float | None
    book: str
    is_sharp: bool
    is_target: bool
    odds_over: int | None = None
    odds_under: int | None = None
    odds_yes: int | None = None
    odds_no: int | None = None
    alternate: bool = False
    home_team: str = ""
    away_team: str = ""
    last_update: str = ""


@dataclass(frozen=True)
class ConsensusResult:
    p_over: float
    p_under: float
    method: str
    n_books: int
    n_sharp_books: int
    n_all_books: int
    books: tuple[str, ...]
    sharp_books: tuple[str, ...]
    width_cents: int
    hold_pct: float
    p_power: float
    p_shin: float
    p_probit: float
    target_on_line: bool = False
    lines: tuple[float, ...] = ()

    @property
    def market_width_cents(self) -> int:
        return self.width_cents

    @property
    def n_sharp(self) -> int:
        return self.n_sharp_books

    @property
    def total_books(self) -> int:
        return self.n_books


@dataclass(frozen=True)
class PricingConfig:
    base_weight: float = DEFAULT_BLEND_WEIGHT
    max_width_cents: int = MAX_MARKET_WIDTH_CENTS
    min_sharp_books: int = MIN_SHARP_BOOKS
    max_disagreement: float = MAX_DISAGREEMENT
    max_single_leg_ev: float = MAX_SINGLE_LEG_EV
    thin_rec_yds_line: float = THIN_REC_YDS_LINE
    thin_receptions_line: float = THIN_RECEPTIONS_LINE
    scheme_max_shift: float = SCHEME_MAX_SHIFT
    devig_method: str = "power"
    target_book: str = TARGET_BOOK
    allow_target_fallback: bool = False
    #: Pure top-down mode: w = 1.0, zero DIY blend, 3+ books, <=30c width.
    top_down_only: bool = False
    top_down_min_books: int = TOP_DOWN_MIN_BOOKS
    top_down_max_width_cents: int = TOP_DOWN_MAX_WIDTH_CENTS
    top_down_min_boost_ev: float = TOP_DOWN_MIN_BOOST_EV
    top_down_min_arb_ev: float = TOP_DOWN_MIN_ARB_EV


DEFAULT_CONFIG = PricingConfig()


@dataclass(frozen=True)
class PricingDecision:
    p_diy: float
    p_sharp_novig: float | None
    p_final: float | None
    weight: float
    target_odds: int
    side: str
    market: str
    line: float | None
    ev: float | None
    approved: bool
    reasons: tuple[str, ...]
    flags: tuple[str, ...] = ()
    n_books: int = 0
    n_sharp_books: int = 0
    width_cents: int | None = None
    hold_pct: float | None = None
    hardrock_off_market: bool = False
    scheme_shift: float = 0.0
    p_power: float | None = None
    p_shin: float | None = None
    p_probit: float | None = None
    fair_decimal: float | None = None
    price_arb: bool = False
    top_down_only: bool = False

    @property
    def market_width_cents(self) -> int | None:
        return self.width_cents

    @property
    def n_sharp_books_present(self) -> int:
        return self.n_sharp_books

    @property
    def is_plus_ev(self) -> bool:
        return bool(self.approved and self.ev is not None and self.ev > 0.0)

    @property
    def rejected(self) -> bool:
        return not self.approved


def canonical_book(book: str) -> str:
    token = str(book or "").strip().lower()
    token = normalize_platform(token)
    return BOOK_ALIASES.get(token, token)


def is_sharp_book(book: str) -> bool:
    return canonical_book(book) in SHARP_BOOKS


def is_target_book(book: str, target_book: str = TARGET_BOOK) -> bool:
    return canonical_book(book) == canonical_book(target_book)


def canonical_market(value: str) -> str:
    token = str(value or "").strip().lower()
    if token.endswith("_alternate"):
        token = token[: -len("_alternate")]
    if token in MARKET_TO_STAT:
        token = MARKET_TO_STAT[token]
    return canonical_stat(token)


def _american(value: object) -> int | None:
    if value is None:
        return None
    text = str(value).strip().replace("+", "")
    if not text:
        return None
    try:
        odds = int(round(float(text)))
    except ValueError:
        return None
    if odds == 0 or -100 < odds < 100:
        return None
    return odds


def _normalize_pair(p_over: float, p_under: float) -> tuple[float, float]:
    total = p_over + p_under
    if total <= 0.0:
        raise ValueError("de-vig probabilities must be positive")
    return p_over / total, p_under / total


def _implied_pair(odds_over: int, odds_under: int) -> tuple[float, float, float]:
    pi_over = american_to_implied(odds_over)
    pi_under = american_to_implied(odds_under)
    return pi_over, pi_under, pi_over + pi_under - 1.0


def power_devig(odds_over: int, odds_under: int) -> DevigResult:
    """Power de-vig: find k with ``pi_over**k + pi_under**k = 1``."""

    pi_over, pi_under, overround = _implied_pair(odds_over, odds_under)
    width = market_width_cents(odds_over, odds_under)
    if overround <= 0.0:
        p_over, p_under = _normalize_pair(pi_over, pi_under)
        return DevigResult(p_over, p_under, "power", 1.0, 0.0, 0.0, width, overround * 100.0)

    def objective(k: float) -> float:
        return (pi_over**k) + (pi_under**k) - 1.0

    k_opt = 1.0
    for low, high in ((1.0, 8.0), (0.05, 32.0), (0.001, 256.0)):
        try:
            k_opt = float(brentq(objective, low, high))
            break
        except ValueError:
            continue
    else:
        raise ValueError("power de-vig could not bracket k")
    p_over, p_under = _normalize_pair(pi_over**k_opt, pi_under**k_opt)
    return DevigResult(p_over, p_under, "power", k_opt, 0.0, 0.0, width, overround * 100.0)


def shin_devig(odds_over: int, odds_under: int) -> DevigResult:
    """Shin de-vig with an insider-proportion parameter z."""

    pi_over, pi_under, overround = _implied_pair(odds_over, odds_under)
    width = market_width_cents(odds_over, odds_under)
    total = pi_over + pi_under
    if total <= 1.0:
        p_over, p_under = _normalize_pair(pi_over, pi_under)
        return DevigResult(p_over, p_under, "shin", 1.0, 0.0, 0.0, width, overround * 100.0)

    def shin_probs(z: float) -> tuple[float, float]:
        denom = 2.0 * (1.0 - z)
        vals = []
        for pi in (pi_over, pi_under):
            root = math.sqrt(z * z + 4.0 * (1.0 - z) * (pi * pi) / total)
            vals.append((root - z) / denom)
        return vals[0], vals[1]

    def objective(z: float) -> float:
        a, b = shin_probs(z)
        return a + b - 1.0

    z_opt = 0.0
    for low, high in ((1e-9, 0.5), (1e-9, 0.999999)):
        try:
            z_opt = float(brentq(objective, low, high))
            break
        except ValueError:
            continue
    else:
        # Fall back to power-like normalization if Shin cannot bracket.
        return power_devig(odds_over, odds_under)
    p_over, p_under = shin_probs(z_opt)
    p_over, p_under = _normalize_pair(max(p_over, 0.0), max(p_under, 0.0))
    return DevigResult(p_over, p_under, "shin", 1.0, z_opt, 0.0, width, overround * 100.0)


def probit_devig(odds_over: int, odds_under: int) -> DevigResult:
    """Probit de-vig: shift implied z-scores until the probabilities sum to 1."""

    pi_over, pi_under, overround = _implied_pair(odds_over, odds_under)
    width = market_width_cents(odds_over, odds_under)
    total = pi_over + pi_under
    if total <= 1.0:
        p_over, p_under = _normalize_pair(pi_over, pi_under)
        return DevigResult(p_over, p_under, "probit", 1.0, 0.0, 0.0, width, overround * 100.0)

    eps = 1e-12
    z_over = float(norm.ppf(min(max(pi_over, eps), 1.0 - eps)))
    z_under = float(norm.ppf(min(max(pi_under, eps), 1.0 - eps)))

    def objective(shift: float) -> float:
        return float(norm.cdf(z_over - shift) + norm.cdf(z_under - shift) - 1.0)

    shift = 0.0
    for low, high in ((0.0, 10.0), (-10.0, 20.0), (0.0, 40.0)):
        try:
            shift = float(brentq(objective, low, high))
            break
        except ValueError:
            continue
    else:
        return power_devig(odds_over, odds_under)
    p_over = float(norm.cdf(z_over - shift))
    p_under = float(norm.cdf(z_under - shift))
    p_over, p_under = _normalize_pair(max(p_over, eps), max(p_under, eps))
    return DevigResult(p_over, p_under, "probit", 1.0, 0.0, shift, width, overround * 100.0)


def multiplicative_devig(odds_over: int, odds_under: int) -> DevigResult:
    pi_over, pi_under, overround = _implied_pair(odds_over, odds_under)
    p_over, p_under = _normalize_pair(pi_over, pi_under)
    return DevigResult(
        p_over,
        p_under,
        "multiplicative",
        1.0,
        0.0,
        0.0,
        market_width_cents(odds_over, odds_under),
        overround * 100.0,
    )


def additive_devig(odds_over: int, odds_under: int) -> DevigResult:
    pi_over, pi_under, overround = _implied_pair(odds_over, odds_under)
    width = market_width_cents(odds_over, odds_under)
    if overround <= 0.0:
        p_over, p_under = _normalize_pair(pi_over, pi_under)
        return DevigResult(p_over, p_under, "additive", 1.0, 0.0, 0.0, width, overround * 100.0)
    half = overround / 2.0
    p_over, p_under = _normalize_pair(pi_over - half, pi_under - half)
    return DevigResult(p_over, p_under, "additive", 1.0, 0.0, 0.0, width, overround * 100.0)


def devig_two_way_multi(
    odds_over: int, odds_under: int, method: str = "power"
) -> DevigResult:
    token = str(method or "power").strip().lower()
    if token == "power":
        return power_devig(odds_over, odds_under)
    if token == "shin":
        return shin_devig(odds_over, odds_under)
    if token in {"probit", "normal"}:
        return probit_devig(odds_over, odds_under)
    if token in {"multiplicative", "mult", "naive"}:
        return multiplicative_devig(odds_over, odds_under)
    if token == "additive":
        return additive_devig(odds_over, odds_under)
    raise ValueError(f"unknown de-vig method: {method}")


devig_pair = devig_two_way_multi


def devig_three_way(odds: int | Sequence[int], under_odds: int | None = None) -> dict[str, DevigResult]:
    """Return Power, Shin, and Probit results for one two-way market."""

    if isinstance(odds, Sequence) and not isinstance(odds, (str, bytes)):
        if len(odds) != 2:
            raise ValueError("devig_three_way needs exactly two American prices")
        over, under = int(odds[0]), int(odds[1])
    else:
        if under_odds is None:
            raise ValueError("devig_three_way needs odds_over and odds_under")
        over, under = int(odds), int(under_odds)
    return {
        "power": power_devig(over, under),
        "shin": shin_devig(over, under),
        "probit": probit_devig(over, under),
    }


def _quote_book(quote: Any) -> str:
    return canonical_book(str(getattr(quote, "book", "") or ""))


def _quote_line(quote: Any) -> float | None:
    line = getattr(quote, "line", None)
    try:
        return None if line is None else float(line)
    except (TypeError, ValueError):
        return None


def _same_line(quote: Any, line: float | None) -> bool:
    qline = _quote_line(quote)
    if line is None:
        return qline is None
    if qline is None:
        return False
    return abs(qline - float(line)) <= 1e-9


def _side_value(p_over: float, side: str) -> float:
    token = str(side or "").strip().lower()
    if token in MORE_SIDES:
        return float(p_over)
    if token in LESS_SIDES:
        return float(1.0 - p_over)
    raise ValueError(f"unknown side: {side}")


def _average(values: Iterable[float]) -> float:
    items = list(values)
    if not items:
        return float("nan")
    return sum(items) / len(items)


def consensus_probability(
    quotes: Sequence[Any],
    *,
    side: str = "over",
    method: str = "power",
    line: float | None = None,
    exclude_target: bool = True,
    target_book: str = TARGET_BOOK,
    sharp_only: bool = False,
) -> ConsensusResult | None:
    """Consensus no-vig probability across books quoting the same line.

    Target-book quotes are excluded by default (canon C22). Sharp books are
    preferred; when ``sharp_only`` is false and no sharp quote exists, other
    non-target books still form the consensus and ``n_sharp_books`` reports 0.
    """

    target = canonical_book(target_book)
    candidates: list[Any] = []
    for quote in quotes:
        if not getattr(quote, "two_way", lambda: True)():
            continue
        if exclude_target and _quote_book(quote) == target:
            continue
        if line is not None and not _same_line(quote, line):
            continue
        odds_over = _american(getattr(quote, "odds_over", None))
        odds_under = _american(getattr(quote, "odds_under", None))
        if odds_over is None or odds_under is None:
            continue
        candidates.append(quote)
    if not candidates:
        return None

    sharp_candidates = [quote for quote in candidates if is_sharp_book(_quote_book(quote))]
    chosen = sharp_candidates if sharp_candidates else ([] if sharp_only else candidates)
    if not chosen:
        return None

    power_values: list[float] = []
    shin_values: list[float] = []
    probit_values: list[float] = []
    widths: list[int] = []
    holds: list[float] = []
    books: list[str] = []
    sharp_books: list[str] = []
    lines: list[float] = []
    for quote in chosen:
        book = _quote_book(quote)
        odds_over = int(_american(getattr(quote, "odds_over", None)))
        odds_under = int(_american(getattr(quote, "odds_under", None)))
        try:
            power = power_devig(odds_over, odds_under)
            shin = shin_devig(odds_over, odds_under)
            probit = probit_devig(odds_over, odds_under)
        except (ValueError, ZeroDivisionError):
            continue
        power_values.append(power.p_over)
        shin_values.append(shin.p_over)
        probit_values.append(probit.p_over)
        widths.append(power.market_width_cents)
        holds.append(power.hold_pct)
        books.append(book)
        if is_sharp_book(book):
            sharp_books.append(book)
        qline = _quote_line(quote)
        if qline is not None:
            lines.append(qline)
    if not power_values:
        return None

    p_power = _average(power_values)
    p_shin = _average(shin_values)
    p_probit = _average(probit_values)
    token = str(method or "power").strip().lower()
    if token == "power":
        p_over = p_power
    elif token == "shin":
        p_over = p_shin
    elif token in {"probit", "normal"}:
        p_over = p_probit
    elif token in {"power_shin", "shin_power", "top_down"}:
        p_over = (p_power + p_shin) / 2.0
    elif token in {"dual", "blend", "average", "consensus"}:
        p_over = (p_power + p_shin + p_probit) / 3.0
    else:
        raise ValueError(f"unknown consensus method: {method}")
    p_over = min(max(p_over, 1e-9), 1.0 - 1e-9)
    target_on_line = any(
        _quote_book(quote) == target and _same_line(quote, line) for quote in quotes
    )
    all_two_way_lines = {
        _quote_book(quote)
        for quote in quotes
        if getattr(quote, "two_way", lambda: True)() and _same_line(quote, line)
    }
    return ConsensusResult(
        p_over=p_over,
        p_under=1.0 - p_over,
        method=token,
        n_books=len(set(books)),
        n_sharp_books=len(set(sharp_books)),
        n_all_books=len(all_two_way_lines),
        books=tuple(dict.fromkeys(books)),
        sharp_books=tuple(dict.fromkeys(sharp_books)),
        width_cents=max(widths) if widths else 0,
        hold_pct=_average(holds),
        p_power=p_power,
        p_shin=p_shin,
        p_probit=p_probit,
        target_on_line=target_on_line,
        lines=tuple(sorted(set(lines))),
    )


def consensus_sharp_novig(
    quotes: Sequence[Any],
    *,
    side: str = "over",
    method: str = "power",
    line: float | None = None,
    target_book: str = TARGET_BOOK,
) -> ConsensusResult | None:
    """Sharp-only consensus excluding the target book."""

    return consensus_probability(
        quotes,
        side=side,
        method=method,
        line=line,
        exclude_target=True,
        target_book=target_book,
        sharp_only=True,
    )


def blend_market_anchor(
    p_diy: float,
    p_sharp_novig: float,
    *,
    weight: float = DEFAULT_BLEND_WEIGHT,
    n_books: int = 0,
    hardrock_off_market: bool = False,
) -> tuple[float, float]:
    """``p_final = w * p_sharp_novig + (1 - w) * p_diy``.

    When at least three books quote and Hard Rock is off the consensus line,
    the weight is 1.0 (pure top-down).
    """

    if not 0.0 <= weight <= 1.0:
        raise ValueError("blend weight must be between 0 and 1")
    if not 0.0 < p_diy < 1.0:
        raise ValueError("p_diy must be in (0, 1)")
    if not 0.0 < p_sharp_novig < 1.0:
        raise ValueError("p_sharp_novig must be in (0, 1)")
    chosen = 1.0 if (n_books >= OFF_MARKET_TOP_DOWN_BOOKS and hardrock_off_market) else weight
    blended = chosen * float(p_sharp_novig) + (1.0 - chosen) * float(p_diy)
    return min(max(blended, 1e-9), 1.0 - 1e-9), chosen


#: Lower-case alias used by some callers.
blend_probability = blend_market_anchor


def _resolve_role(
    *,
    position: str | None,
    role_rank: int | None,
    depth_rank: int | None,
    role: str | None,
) -> tuple[str, int | None]:
    pos = str(position or "").strip().upper()
    rank = role_rank if role_rank is not None else depth_rank
    text = str(role or "").strip().upper()
    if not pos and text:
        pos = "".join(ch for ch in text if ch.isalpha())
    if rank is None and text:
        digits = "".join(ch for ch in text if ch.isdigit())
        if digits:
            rank = int(digits)
    if pos in {"WR", "WIDE RECEIVER"}:
        pos = "WR"
    elif pos in {"TE", "TIGHT END"}:
        pos = "TE"
    return pos, rank


def _is_thin_role(position: str, rank: int | None, role: str | None) -> bool:
    token = str(role or "").strip().upper()
    if token in {"WR4", "WR5", "WR6", "TE3", "TE4", "TE5"}:
        return True
    if rank is None:
        return False
    if position == "WR":
        return rank >= 4
    if position == "TE":
        return rank >= 3
    return False


def _is_primary_starter(position: str, rank: int | None, role: str | None) -> bool:
    token = str(role or "").strip().upper()
    if token in {"WR1", "WR2", "TE1", "TE2", "RB1", "QB1"}:
        return True
    if rank is None:
        return False
    if position in {"WR", "TE", "RB"}:
        return rank <= 2
    return rank <= 1


def _hardrock_off_market(quotes: Sequence[Any], line: float | None, target_book: str) -> bool:
    target = canonical_book(target_book)
    target_quotes = [
        quote for quote in quotes
        if _quote_book(quote) == target and getattr(quote, "two_way", lambda: True)()
    ]
    if not target_quotes:
        return True
    if line is None:
        return False
    return not any(_same_line(quote, line) for quote in target_quotes)


def _target_on_line(quotes: Sequence[Any], line: float | None, target_book: str) -> bool:
    return not _hardrock_off_market(quotes, line, target_book)


def price_leg(
    *,
    p_diy: float,
    target_odds: int,
    quotes: Sequence[Any] | None = None,
    side: str,
    line: float | None = None,
    market: str,
    player_name: str = "",
    position: str | None = None,
    role: str | None = None,
    role_rank: int | None = None,
    depth_rank: int | None = None,
    qb_is_backup: bool = False,
    qb_status: str | None = None,
    scheme_edge: float = 0.0,
    breaking_injury_news: bool = False,
    config: PricingConfig | None = None,
    p_sharp_novig: float | None = None,
    n_books: int | None = None,
    n_sharp_books: int | None = None,
    width_cents: int | None = None,
    hardrock_off_market: bool | None = None,
    p_power: float | None = None,
    p_shin: float | None = None,
    p_probit: float | None = None,
) -> PricingDecision:
    """Price one leg against the sharp anchor and apply the hard filters.

    ``p_diy`` is the standalone model probability for the picked side. The
    sharp probability, book counts, and width come from ``quotes`` unless
    passed as explicit overrides.
    """

    cfg = config or DEFAULT_CONFIG
    token_side = str(side or "").strip().lower()
    if token_side in MORE_SIDES:
        canonical_s = "over"
    elif token_side in LESS_SIDES:
        canonical_s = "under"
    else:
        raise ValueError(f"unknown side: {side}")
    odds = _american(target_odds)
    if odds is None:
        raise ValueError(f"target odds are not a legal American price: {target_odds}")
    market_token = canonical_market(market)
    if is_banned_quarter_prop(market_token):
        return PricingDecision(
            p_diy=float(p_diy),
            p_sharp_novig=None,
            p_final=None,
            weight=0.0,
            target_odds=odds,
            side=canonical_s,
            market=market_token,
            line=line,
            ev=None,
            approved=False,
            reasons=("BANNED_QUARTER_PROP",),
        )

    reasons: list[str] = []
    flags: list[str] = []
    consensus: ConsensusResult | None = None
    if quotes is not None:
        consensus = consensus_probability(
            quotes,
            side=canonical_s,
            method=cfg.devig_method,
            line=line,
            exclude_target=True,
            target_book=cfg.target_book,
        )
        if consensus is not None:
            p_sharp_side = (
                consensus.p_over if canonical_s == "over" else consensus.p_under
            )
            p_sharp_novig = p_sharp_side if p_sharp_novig is None else p_sharp_novig
            if n_books is None:
                n_books = consensus.n_books
            if n_sharp_books is None:
                n_sharp_books = consensus.n_sharp_books
            if width_cents is None:
                width_cents = consensus.width_cents
            if p_power is None:
                p_power = consensus.p_power if canonical_s == "over" else 1.0 - consensus.p_power
            if p_shin is None:
                p_shin = consensus.p_shin if canonical_s == "over" else 1.0 - consensus.p_shin
            if p_probit is None:
                p_probit = (
                    consensus.p_probit if canonical_s == "over" else 1.0 - consensus.p_probit
                )
        if hardrock_off_market is None:
            hardrock_off_market = _hardrock_off_market(quotes, line, cfg.target_book)
    if p_sharp_novig is None:
        reasons.append("NO_SHARP_CONSENSUS")
        return PricingDecision(
            p_diy=float(p_diy),
            p_sharp_novig=None,
            p_final=None,
            weight=0.0,
            target_odds=odds,
            side=canonical_s,
            market=market_token,
            line=line,
            ev=None,
            approved=False,
            reasons=tuple(reasons),
            n_books=int(n_books or 0),
            n_sharp_books=int(n_sharp_books or 0),
            width_cents=width_cents,
            hardrock_off_market=bool(hardrock_off_market),
            p_power=p_power,
            p_shin=p_shin,
            p_probit=p_probit,
        )

    n_books = int(n_books if n_books is not None else (consensus.n_books if consensus else 0))
    n_sharp_books = int(
        n_sharp_books
        if n_sharp_books is not None
        else (consensus.n_sharp_books if consensus else 0)
    )
    if consensus is None and n_sharp_books == 0 and n_books > 0:
        n_sharp_books = n_books
    hardrock_off_market = bool(hardrock_off_market)
    if width_cents is None and consensus is not None:
        width_cents = consensus.width_cents
    hold_pct = consensus.hold_pct if consensus is not None else None

    # Market-anchored Bayesian blend, or pure top-down w = 1.0.
    if cfg.top_down_only:
        p_final = min(max(float(p_sharp_novig), 1e-9), 1.0 - 1e-9)
        weight = 1.0
    else:
        p_final, weight = blend_market_anchor(
            float(p_diy),
            float(p_sharp_novig),
            weight=cfg.base_weight,
            n_books=n_books,
            hardrock_off_market=hardrock_off_market,
        )

    pos, rank = _resolve_role(
        position=position, role_rank=role_rank, depth_rank=depth_rank, role=role
    )
    scheme_shift = 0.0
    if cfg.top_down_only:
        if scheme_edge:
            flags.append("TOP_DOWN_IGNORES_DIY")
    elif scheme_edge and _is_primary_starter(pos, rank, role):
        scheme_shift = max(-cfg.scheme_max_shift, min(cfg.scheme_max_shift, float(scheme_edge)))
        p_final = min(max(p_final + scheme_shift, 1e-9), 1.0 - 1e-9)
    elif scheme_edge:
        flags.append("SCHEME_EDGE_IGNORED_NON_PRIMARY")

    decimal = american_to_decimal(odds)
    ev = p_final * decimal - 1.0
    fair_decimal = 1.0 / float(p_sharp_novig) if p_sharp_novig > 0.0 else None

    # Auto-veto WR/TE overs on a confirmed backup/unproven QB.
    qb_token = str(qb_status or "").strip().lower()
    backup_flag = bool(qb_is_backup) or qb_token in {"backup", "unproven", "rookie-backup"}
    if (
        backup_flag
        and pos in {"WR", "TE"}
        and canonical_s == "over"
        and market_token in {"rec_yds", "receptions"}
    ):
        reasons.append("BACKUP_QB_WR_TE_OVER_VETO")

    # Thin-role, low-line noise trap, unless this is a pure top-down price arb.
    thin_role = _is_thin_role(pos, rank, role)
    low_line = (
        (market_token == "rec_yds" and line is not None and float(line) < cfg.thin_rec_yds_line)
        or (
            market_token == "receptions"
            and line is not None
            and float(line) < cfg.thin_receptions_line
        )
    )
    price_arb = bool(
        p_sharp_novig * decimal > 1.0 + 1e-9 and n_sharp_books >= 3
    )
    if thin_role and low_line and not price_arb:
        reasons.append("THIN_ROLE_LOW_LINE_TRAP")

    # Hard market-quality filters. They block a +EV claim, not the math.
    if cfg.top_down_only:
        sharp_books_for_filter = n_sharp_books if n_sharp_books else n_books
        if n_books < int(cfg.top_down_min_books) or sharp_books_for_filter < int(
            cfg.top_down_min_books
        ):
            reasons.append("TOP_DOWN_REQUIRES_3_BOOKS")
        if width_cents is None or int(width_cents) > int(cfg.top_down_max_width_cents):
            reasons.append("TOP_DOWN_WIDTH_OVER_30")
        if width_cents is not None and int(width_cents) > int(cfg.max_width_cents):
            reasons.append("WIDE_MARKET")
    else:
        if width_cents is not None and int(width_cents) > int(cfg.max_width_cents):
            reasons.append("WIDE_MARKET")
        if n_sharp_books < int(cfg.min_sharp_books):
            reasons.append("INSUFFICIENT_SHARP_BOOKS")

    # Circuit breakers. In pure top-down mode the DIY probability is unused.
    disagreement = abs(float(p_diy) - float(p_sharp_novig))
    if cfg.top_down_only:
        if disagreement > cfg.max_disagreement:
            flags.append("DIY_DISAGREEMENT_IGNORED_TOP_DOWN")
        if ev > cfg.max_single_leg_ev:
            flags.append("TOP_DOWN_LARGE_EV")
    else:
        if disagreement > cfg.max_disagreement:
            if breaking_injury_news:
                flags.append("MODEL_DISAGREEMENT_INJURY_NEWS")
            else:
                reasons.append("MODEL_DISAGREEMENT")
        if ev > cfg.max_single_leg_ev:
            if breaking_injury_news:
                flags.append("IMPLAUSIBLE_EV_INJURY_NEWS")
            else:
                reasons.append("IMPLAUSIBLE_EV")

    approved = not reasons
    return PricingDecision(
        p_diy=float(p_diy),
        p_sharp_novig=float(p_sharp_novig),
        p_final=p_final,
        weight=weight,
        target_odds=odds,
        side=canonical_s,
        market=market_token,
        line=line,
        ev=ev,
        approved=approved,
        reasons=tuple(reasons),
        flags=tuple(flags),
        n_books=n_books,
        n_sharp_books=n_sharp_books,
        width_cents=width_cents,
        hold_pct=hold_pct,
        hardrock_off_market=hardrock_off_market,
        scheme_shift=scheme_shift,
        p_power=p_power,
        p_shin=p_shin,
        p_probit=p_probit,
        fair_decimal=fair_decimal,
        price_arb=price_arb,
        top_down_only=bool(cfg.top_down_only),
    )


def price_market_leg(
    *,
    p_diy: float,
    target_odds: int,
    quotes: Sequence[Any],
    side: str,
    line: float | None,
    market: str,
    player_name: str = "",
    position: str | None = None,
    role: str | None = None,
    role_rank: int | None = None,
    depth_rank: int | None = None,
    qb_is_backup: bool = False,
    qb_status: str | None = None,
    scheme_edge: float = 0.0,
    breaking_injury_news: bool = False,
    config: PricingConfig | None = None,
) -> PricingDecision:
    """Convenience wrapper: filter ``quotes`` to this line then price."""

    cfg = config or DEFAULT_CONFIG
    if player_name:
        folded = fold_name(player_name)
        filtered = [
            quote
            for quote in quotes
            if not getattr(quote, "player", "")
            or fold_name(str(getattr(quote, "player"))) == folded
        ]
        quotes = filtered or list(quotes)
    if line is not None:
        matching = [quote for quote in quotes if _same_line(quote, line)]
        if matching:
            quotes = matching
    return price_leg(
        p_diy=p_diy,
        target_odds=target_odds,
        quotes=quotes,
        side=side,
        line=line,
        market=market,
        player_name=player_name,
        position=position,
        role=role,
        role_rank=role_rank,
        depth_rank=depth_rank,
        qb_is_backup=qb_is_backup,
        qb_status=qb_status,
        scheme_edge=scheme_edge,
        breaking_injury_news=breaking_injury_news,
        config=cfg,
    )


def _events_from_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        for key in ("odds", "events", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        if "bookmakers" in payload:
            return [payload]
        return []
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


def _resolve_team_code(name: str) -> str:
    if not name:
        return ""
    try:
        from ceminiparlays.odds_api import team_code

        return normalize_team(team_code(name))
    except Exception:
        return normalize_team(name)


def ingest_odds_api_events(
    payload: Any,
    *,
    target_book: str = TARGET_BOOK,
    include_alternates: bool = True,
    skipped: list[str] | None = None,
) -> list[PropQuote]:
    """Ingest all US and EU books from an Odds API event payload.

    Quarter props are blocked permanently. ``skipped`` receives one note per
    blocked market key. Normal books and ``_alternate`` books share one
    canonical market name and carry an ``alternate`` flag.
    """

    target = canonical_book(target_book)
    notes = skipped if skipped is not None else []
    out: list[PropQuote] = []
    seen: set[tuple[str, str, str, str, str, str]] = set()
    for event in _events_from_payload(payload):
        event_id = str(event.get("id") or "")
        home = _resolve_team_code(str(event.get("home_team") or ""))
        away = _resolve_team_code(str(event.get("away_team") or ""))
        for bookmaker in event.get("bookmakers") or []:
            book = canonical_book(str(bookmaker.get("key") or bookmaker.get("title") or ""))
            if not book:
                continue
            for market in bookmaker.get("markets") or []:
                raw_key = str(market.get("key") or "").strip().lower()
                if not raw_key:
                    continue
                if is_banned_quarter_prop(raw_key):
                    note = f"BANNED_QUARTER_PROP {raw_key}"
                    if note not in notes:
                        notes.append(note)
                    continue
                alternate = raw_key.endswith("_alternate")
                if alternate and not include_alternates:
                    continue
                base_key = raw_key[: -len("_alternate")] if alternate else raw_key
                if base_key not in MARKET_TO_STAT:
                    continue
                market_stat = MARKET_TO_STAT[base_key]
                if market_stat == "anytime_td":
                    grouped: dict[str, dict[str, int | None]] = {}
                    for outcome in market.get("outcomes") or []:
                        name = str(outcome.get("name") or "").strip().lower()
                        player = str(outcome.get("description") or "").strip()
                        price = _american(outcome.get("price"))
                        if not player or price is None:
                            continue
                        bucket = grouped.setdefault(player, {"yes": None, "no": None})
                        if name in {"yes", "over"}:
                            bucket["yes"] = price
                        elif name in {"no", "under"}:
                            bucket["no"] = price
                    for player, bucket in grouped.items():
                        if bucket.get("yes") is None:
                            continue
                        key = (event_id, fold_name(player), market_stat, "", book, "alt" if alternate else "")
                        if key in seen:
                            continue
                        seen.add(key)
                        out.append(
                            PropQuote(
                                event_id=event_id,
                                player_name=player,
                                player_key=fold_name(player),
                                market=market_stat,
                                line=None,
                                book=book,
                                is_sharp=book in SHARP_BOOKS,
                                is_target=book == target,
                                odds_yes=bucket.get("yes"),
                                odds_no=bucket.get("no"),
                                alternate=alternate,
                                home_team=home,
                                away_team=away,
                                last_update=str(market.get("last_update") or ""),
                            )
                        )
                    continue
                grouped_pair: dict[tuple[str, float], dict[str, int | None]] = {}
                for outcome in market.get("outcomes") or []:
                    name = str(outcome.get("name") or "").strip().lower()
                    player = str(outcome.get("description") or "").strip()
                    point = outcome.get("point")
                    price = _american(outcome.get("price"))
                    if not player or point is None or price is None:
                        continue
                    if name not in {"over", "under"}:
                        continue
                    try:
                        line_value = float(point)
                    except (TypeError, ValueError):
                        continue
                    bucket = grouped_pair.setdefault((player, line_value), {"over": None, "under": None})
                    bucket[name] = price
                for (player, line_value), bucket in grouped_pair.items():
                    if bucket.get("over") is None and bucket.get("under") is None:
                        continue
                    key = (
                        event_id,
                        fold_name(player),
                        market_stat,
                        f"{line_value:g}",
                        book,
                        "alt" if alternate else "",
                    )
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append(
                        PropQuote(
                            event_id=event_id,
                            player_name=player,
                            player_key=fold_name(player),
                            market=market_stat,
                            line=line_value,
                            book=book,
                            is_sharp=book in SHARP_BOOKS,
                            is_target=book == target,
                            odds_over=bucket.get("over"),
                            odds_under=bucket.get("under"),
                            alternate=alternate,
                            home_team=home,
                            away_team=away,
                            last_update=str(market.get("last_update") or ""),
                        )
                    )
    return out


def quotes_for_line(
    prop_quotes: Sequence[PropQuote],
    *,
    player_key: str,
    market: str,
    line: float | None,
    alternate: bool | None = None,
) -> list[BookQuote]:
    """Convert ingested prop quotes on one exact player/market/line to quotes."""

    folded = fold_name(player_key)
    stat = canonical_market(market)
    out: list[BookQuote] = []
    for quote in prop_quotes:
        if quote.player_key != folded or quote.market != stat:
            continue
        if alternate is not None and quote.alternate != alternate:
            continue
        if line is None:
            if quote.line is not None:
                continue
        elif quote.line is None or abs(float(quote.line) - float(line)) > 1e-9:
            continue
        out.append(
            BookQuote(
                book=quote.book,
                odds_over=quote.odds_over,
                odds_under=quote.odds_under,
                line=quote.line,
                is_sharp=quote.is_sharp,
                is_target=quote.is_target,
                player=quote.player_name,
                market=quote.market,
                alternate=quote.alternate,
            )
        )
    return out


@dataclass(frozen=True)
class SchemeLean:
    player_name: str
    market: str
    side: str
    confirmed: bool
    shift: float


def parse_scheme_md(text: str, *, max_shift: float = SCHEME_MAX_SHIFT) -> list[SchemeLean]:
    """Read bounded scheme leans from a Slate Desk ``scheme.md``.

    Only lines with a ``[CONFIRMED]`` or ``[TENTATIVE]`` marker become leans.
    Confirmed leans are 2%; tentative leans are 1%. A fade becomes an under.
    """

    import re

    lean_re = re.compile(r"\bLean\b(?P<rest>.+?)(?:\[(?P<status>CONFIRMED|TENTATIVE)\]|$)")
    names_re = re.compile(r"\*\*(?P<text>[^*]+)\*\*")
    markets = (
        "pass_yds",
        "rush_yds",
        "rec_yds",
        "receptions",
        "anytime_td",
        "first_td",
    )
    out: list[SchemeLean] = []
    for line in str(text or "").splitlines():
        match = lean_re.search(line)
        if not match:
            continue
        status = str(match.group("status") or "").upper()
        confirmed = status == "CONFIRMED"
        rest = match.group("rest")
        market = next(
            (token for token in markets if re.search(rf"\b{token}\b", rest)),
            "",
        )
        if not market and not confirmed:
            continue
        bold = names_re.findall(rest)
        player = bold[0].strip() if bold else ""
        player = re.sub(rf"\b({'|'.join(markets)})\b", "", player)
        player = re.sub(r"\b(over|under|fade)\b", "", player, flags=re.IGNORECASE)
        player = player.strip(" -/:")
        if not player or not market:
            continue
        side = "under" if re.search(r"\bfade\b", rest, re.IGNORECASE) else "over"
        shift = min(max_shift, 0.02 if confirmed else 0.01)
        out.append(SchemeLean(player, market, side, confirmed, shift))
    return out


def scheme_edge_for(
    leans: Sequence[SchemeLean],
    *,
    player_name: str,
    market: str,
    side: str,
) -> float:
    """The bounded scheme shift for one leg, or 0.0 when no lean matches."""

    folded = fold_name(player_name)
    last = folded.split("_")[-1] if folded else ""
    want_market = canonical_market(market)
    side_token = str(side or "").strip().lower()
    want_side = "over" if side_token in MORE_SIDES else "under"
    for lean in leans:
        if lean.market != want_market or lean.side != want_side:
            continue
        lean_name = fold_name(lean.player_name)
        if lean_name == folded or (last and last in lean_name.split("_")) or folded in lean_name:
            return max(-SCHEME_MAX_SHIFT, min(SCHEME_MAX_SHIFT, float(lean.shift)))
    return 0.0


def load_qb_backup_teams(path: Any) -> dict[str, bool]:
    """Map team -> True when the confirmed starter is a backup or unproven QB.

    ``qb_starters_*.csv`` lists the normal QB1 in ``backups_hard_exclude`` when
    that player is out (for example JAX with Trevor Lawrence out and Quinn
    Ewers starting).
    """

    import csv
    from pathlib import Path

    resolved = Path(path)
    if not resolved.is_file():
        return {}
    out: dict[str, bool] = {}
    with resolved.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            team = normalize_team(str(row.get("team") or ""))
            if not team:
                continue
            backups = str(row.get("backups_hard_exclude") or "").strip()
            status = str(row.get("status") or "").strip().upper()
            out[team] = bool(backups) and status in {"", "CONFIRMED"}
    return out


class MarketAnchoredPricer:
    """Object wrapper around the market-anchored pricing functions."""

    def __init__(self, config: PricingConfig | None = None) -> None:
        self.config = config or DEFAULT_CONFIG

    def consensus(self, quotes: Sequence[Any], **kwargs: Any) -> ConsensusResult | None:
        kwargs.setdefault("target_book", self.config.target_book)
        return consensus_probability(quotes, **kwargs)

    def price(self, **kwargs: Any) -> PricingDecision:
        kwargs.setdefault("config", self.config)
        return price_leg(**kwargs)

    def price_leg(self, **kwargs: Any) -> PricingDecision:
        return self.price(**kwargs)

    def price_market(self, **kwargs: Any) -> PricingDecision:
        kwargs.setdefault("config", self.config)
        return price_market_leg(**kwargs)


# Common aliases kept for callers that name the operation instead of the method.
compute_consensus = consensus_probability
blend = blend_market_anchor
shin = shin_devig
probit = probit_devig
power = power_devig


__all__ = [
    "ALTERNATE_PROP_MARKETS",
    "DEFAULT_BLEND_WEIGHT",
    "DEFAULT_CONFIG",
    "FULL_GAME_PROP_MARKETS",
    "MAX_DISAGREEMENT",
    "MAX_MARKET_WIDTH_CENTS",
    "MAX_SINGLE_LEG_EV",
    "MIN_SHARP_BOOKS",
    "MULTI_BOOK_BOOKMAKERS",
    "MULTI_BOOK_MARKETS",
    "MULTI_BOOK_REGIONS",
    "PAPER_ONLY_GATE",
    "SHARP_BOOKS",
    "SHARP_REFERENCE_BOOKS",
    "TARGET_BOOK",
    "TOP_DOWN_MAX_WIDTH_CENTS",
    "TOP_DOWN_MIN_ARB_EV",
    "TOP_DOWN_MIN_BOOKS",
    "TOP_DOWN_MIN_BOOST_EV",
    "BookQuote",
    "SchemeLean",
    "ConsensusResult",
    "DevigResult",
    "MarketAnchoredPricer",
    "PricingConfig",
    "PricingDecision",
    "ProbitQuote",
    "PropQuote",
    "additive_devig",
    "blend",
    "blend_market_anchor",
    "blend_probability",
    "compute_consensus",
    "canonical_book",
    "canonical_market",
    "consensus_probability",
    "consensus_sharp_novig",
    "devig_pair",
    "devig_three_way",
    "devig_two_way_multi",
    "ingest_odds_api_events",
    "is_sharp_book",
    "is_target_book",
    "load_qb_backup_teams",
    "multiplicative_devig",
    "parse_scheme_md",
    "power",
    "power_devig",
    "price_leg",
    "price_market_leg",
    "probit",
    "probit_devig",
    "quotes_for_line",
    "scheme_edge_for",
    "shin",
    "shin_devig",
]
