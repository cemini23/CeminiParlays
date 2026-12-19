from __future__ import annotations

from dataclasses import dataclass
from math import exp, log, sqrt
from typing import Literal

from scipy.stats import lognorm, norm, poisson

StatFamily = Literal["lognormal", "normal", "poisson"]

#: Continuous yardage markets. A Poisson marginal is never correct here: it is
#: a count law and it saturates an under to 1.0 on a low sample median.
YARDAGE_STATS = frozenset({"rush_rec_yds", "pass_rush_yds"})
#: Smallest SD a fitted yardage law may carry. A degenerate SD turns a line
#: below the median into P = 1.0, which is never a real NFL prop price. The
#: share is a floor only: a typed sigma above it is kept exactly.
YARDAGE_MIN_SIGMA_SHARE = 0.10
YARDAGE_MIN_SIGMA = 2.0


def is_yardage_stat(stat_type: str) -> bool:
    text = (stat_type or "").strip().lower()
    if len(text) > 3 and text[-3:-1] == "_q" and text[-1] in "1234":
        text = text[:-3]
    return text.endswith("_yds") or text in YARDAGE_STATS


@dataclass(frozen=True)
class FairResult:
    fair_p_over: float
    fair_p_under: float
    median: float
    sigma: float
    family: StatFamily
    line: float
    fair_p_push: float = 0.0
    fair_p_at_median: float = 0.5
    note: str = ""


def choose_family(stat_type: str, median: float) -> StatFamily:
    """Pick a marginal family from the wiki decision tree.

    Yardage is checked before the low-median rule. A two-yard receiving median
    over nine games is a real yardage outcome, not a count: Poisson would price
    every under as certain.
    """

    stat_type = (stat_type or "").strip().lower()
    discrete_low = {
        "pass_tds",
        # ``pass_td`` is an accepted spelling alias of ``pass_tds``; a CSV
        # stat_type keeps whatever the operator typed, so both stay Poisson.
        "pass_td",
        "rush_tds",
        "rec_tds",
        "two_plus_td",
        "anytime_td",
        "ints",
        "sacks",
        "interceptions",
    }
    if stat_type in discrete_low:
        return "poisson"
    if is_yardage_stat(stat_type):
        return "lognormal"
    if median < 3:
        return "poisson"
    if stat_type in {"receptions", "pass_att", "pass_cmp", "rush_att"} and median < 8:
        return "poisson"
    return "normal"


def resolve_family(
    stat_type: str, family: str | None, median: float
) -> StatFamily:
    """A typed family, with the yardage guard applied on top of it.

    A cached distributions row may still say ``poisson`` for a yardage market
    from before the guard existed. The guard wins for continuous yardage; an
    explicit Gaussian family stays as typed.
    """

    text = (str(family or "")).strip().lower()
    if is_yardage_stat(stat_type):
        if text in {"lognormal", "normal"}:
            return text  # type: ignore[return-value]
        return "lognormal"
    if text in {"lognormal", "normal", "poisson"}:
        return text  # type: ignore[return-value]
    return choose_family(stat_type, median)


def p_over_line(
    line: float,
    median: float,
    sigma: float,
    family: StatFamily | None = None,
    stat_type: str = "",
) -> FairResult:
    """P(stat > line) from a projected median and dispersion.

    Integer Poisson lines keep their push mass in ``fair_p_push``. It is never
    folded into the under side; callers that cannot handle a void must reject
    the leg instead (see ``--allow-integer-lines``).
    """

    if median <= 0:
        raise ValueError("median must be positive")
    if sigma < 0:
        raise ValueError("sigma must be non-negative")

    resolved = resolve_family(stat_type, family, median)
    if is_yardage_stat(stat_type) and resolved in {"lognormal", "normal"}:
        floor = max(YARDAGE_MIN_SIGMA, YARDAGE_MIN_SIGMA_SHARE * median)
        sigma = max(sigma, floor)
    note = ""
    p_push = 0.0
    p_at_median = 0.5

    if resolved == "lognormal":
        # Solve the log-space SD so the distribution's true SD equals the typed
        # sigma for a given median. With t = e**(sigma_ln**2), the SD relation is
        # (SD / median)**2 = t * (t - 1), so t = (1 + sqrt(1 + 4*CV**2)) / 2
        # (A-11). Using CV directly inflates the SD by sqrt(1 + CV**2).
        cv = sigma / median if median else 0.0
        cv = max(cv, 1e-6)
        t = (1.0 + sqrt(1.0 + 4.0 * cv * cv)) / 2.0
        sigma_ln = sqrt(log(t))
        # scipy lognorm is parameterized by s=sigma_ln and scale=exp(mu_ln)
        mu_ln = log(median)
        dist = lognorm(s=sigma_ln, scale=exp(mu_ln))
        p_over = float(1.0 - dist.cdf(line))
        p_under = 1.0 - p_over
    elif resolved == "normal":
        p_over = float(1.0 - norm.cdf(line, loc=median, scale=max(sigma, 1e-6)))
        p_under = 1.0 - p_over
    elif resolved == "poisson":
        if sigma > 0:
            # mu=median is kept; sigma is not used by the Poisson branch. Flag it
            # loudly instead of silently pretending the dispersion was applied.
            note = "poisson_sigma_ignored"
        if float(line).is_integer():
            level = int(line)
            p_over = float(1.0 - poisson.cdf(level, mu=median))
            p_push = float(poisson.pmf(level, mu=median))
            p_under = 1.0 - p_over - p_push
        else:
            p_over = float(1.0 - poisson.cdf(int(line), mu=median))
            p_under = 1.0 - p_over
        p_at_median = float(1.0 - poisson.cdf(median, mu=median))
    else:
        raise ValueError(f"unknown family: {resolved}")

    eps = 1e-9
    p_over = min(max(p_over, eps), 1.0 - eps)
    p_push = min(max(p_push, 0.0), 1.0)
    if p_push > 0.0:
        p_under = max(1.0 - p_over - p_push, 0.0)
    else:
        p_under = 1.0 - p_over

    return FairResult(
        fair_p_over=p_over,
        fair_p_under=p_under,
        median=median,
        sigma=sigma,
        family=resolved,
        line=line,
        fair_p_push=p_push,
        fair_p_at_median=p_at_median,
        note=note,
    )


def side_probability(result: FairResult, side: str) -> float:
    token = side.strip().lower()
    if token in {"more", "over", "higher", "o"}:
        return result.fair_p_over
    if token in {"less", "under", "lower", "u"}:
        return result.fair_p_under
    raise ValueError(f"unknown side: {side}")
