"""Pre-lock snapshot of the prices a card showed before kickoff.

Grading needs the displayed American price and the model probability that
were on the card. A later board cannot reconstruct them. A paper card may
omit both. A live card that omits either one is saved, and the gap is a
loud warning so Brier score and CLV are not filled with zero.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path

from ceminiparlays.odds import american_to_implied

NO_EVIDENCE = "NO_EVIDENCE"
PRELOCK_FIELDS = (
    "displayed_odds",
    "implied_prob",
    "model_prob",
    "market",
    "side",
    "line",
    "paper",
)


def _american(value: object) -> int | None:
    """An American price, or None when the cell is blank or not a price."""

    if value is None:
        return None
    text = str(value).strip().replace("+", "").replace(",", "")
    if not text or text.upper() == NO_EVIDENCE:
        return None
    try:
        odds = int(float(text))
    except (TypeError, ValueError):
        return None
    if odds == 0 or -100 < odds < 100:
        return None
    return odds


def _probability(value: object) -> float | None:
    """A probability strictly between 0 and 1. Zero is not evidence."""

    if value is None:
        return None
    text = str(value).strip()
    if not text or text.upper() == NO_EVIDENCE:
        return None
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or not 0.0 < number < 1.0:
        return None
    return number


def _line_cell(value: object) -> object:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    try:
        number = float(text)
    except (TypeError, ValueError):
        return text
    if not math.isfinite(number):
        return ""
    return number


def prelock_record(
    *,
    displayed_odds: object,
    model_prob: object,
    market: str,
    side: str,
    line: object,
    paper: bool,
    entity: str = "",
    tier: str = "",
    ticket_id: str = "",
) -> dict[str, object]:
    """One leg as it stood before lock.

    A missing price or model probability is the token ``NO_EVIDENCE``.
    It is not zero.
    """

    odds = _american(displayed_odds)
    model = _probability(model_prob)
    implied = american_to_implied(odds) if odds is not None else None
    return {
        "entity": entity,
        "displayed_odds": NO_EVIDENCE if odds is None else odds,
        "implied_prob": NO_EVIDENCE if implied is None else round(implied, 6),
        "model_prob": NO_EVIDENCE if model is None else round(model, 6),
        "market": market,
        "side": side,
        "line": _line_cell(line),
        "paper": bool(paper),
        "tier": tier,
        "ticket_id": ticket_id,
    }


def prelock_record_from_mapping(row: Mapping[str, object], *, paper: bool) -> dict[str, object]:
    """Build one snapshot row from a card CSV mapping."""

    odds = row.get("displayed_odds")
    if odds in (None, ""):
        odds = row.get("book_american_odds") or row.get("leg_odds")
    model = row.get("model_prob")
    if model in (None, ""):
        model = row.get("leg_model_prob") or row.get("fair_p")
    line = row.get("line")
    if line in (None, ""):
        line = row.get("target_line")
    market = row.get("market") or row.get("stat_type") or ""
    side = row.get("side") or ""
    entity = (
        row.get("entity")
        or row.get("player")
        or row.get("player_name")
        or row.get("player_key")
        or ""
    )
    tier = row.get("tier") or ""
    ticket_id = row.get("ticket_id") or ""
    return prelock_record(
        displayed_odds=odds,
        model_prob=model,
        market=str(market),
        side=str(side),
        line=line,
        paper=paper,
        entity=str(entity),
        tier=str(tier),
        ticket_id=str(ticket_id),
    )


def live_prelock_warnings(records: list[dict[str, object]]) -> list[str]:
    """Loud gaps on a live leg. Paper legs are allowed to omit a price."""

    notes: list[str] = []
    for row in records:
        if row.get("paper"):
            continue
        missing: list[str] = []
        if row.get("displayed_odds") == NO_EVIDENCE:
            missing.append("displayed_odds")
        if row.get("model_prob") == NO_EVIDENCE:
            missing.append("model_prob")
        if not missing:
            continue
        entity = str(row.get("entity") or "").strip()
        notes.append(
            "PRELOCK_MISSING "
            f"{','.join(missing)} {entity} {row.get('market')} "
            f"{row.get('side')} {row.get('line')}".strip()
        )
    return notes


def save_prelock_snapshot(
    path: Path,
    records: list[dict[str, object]],
    *,
    paper: bool,
    extra_warnings: list[str] | None = None,
) -> list[str]:
    """Write the pre-lock artifact. Return the warnings, including live gaps.

    A live card with a missing price or model probability is still written.
    The returned warnings are the loud failure. The caller prints them.
    """

    warnings = [] if paper else live_prelock_warnings(records)
    for note in extra_warnings or []:
        if note not in warnings:
            warnings.append(note)
    payload = {
        "paper": bool(paper),
        "legs": records,
        "warnings": warnings,
    }
    resolved = Path(path)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return warnings
