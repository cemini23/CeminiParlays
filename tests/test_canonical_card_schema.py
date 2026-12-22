"""Canonical hardrock_card CSV schema and ticket-level model probability."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from ceminiparlays.compose import PRELOCK_CARD_FIELDS, write_dated_card_files
from ceminiparlays.io import LineRow
from ceminiparlays.slips import EvaluatedLeg

ROOT = Path(__file__).resolve().parents[1]


def test_week15_and_week14_cards_use_canonical_columns() -> None:
    for rel in (
        "config/week15/hardrock_card_2026-12-20.csv",
        "config/week14/hardrock_card_2026-12-13.csv",
    ):
        path = ROOT / rel
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            rows = list(reader)
            fields = reader.fieldnames or []
        assert "market" in fields
        assert "stat_type" not in fields
        assert "ticket_model_prob" in fields
        assert "displayed_odds" in fields
        assert "model_prob" in fields
        assert rows
        assert all(row["side"] in {"over", "under"} for row in rows)
        # ticket_model_prob is the product of the leg model probabilities.
        by_ticket: dict[str, list[dict[str, str]]] = {}
        for row in rows:
            by_ticket.setdefault(row["ticket_id"], []).append(row)
        for ticket_rows in by_ticket.values():
            joint = 1.0
            for row in ticket_rows:
                joint *= float(row["model_prob"])
            assert float(ticket_rows[0]["ticket_model_prob"]) == pytest.approx(
                joint, abs=1e-5
            )


def _leg(name: str, prob: float) -> EvaluatedLeg:
    row = LineRow(
        slate_id="2026-12-20",
        platform="hardrock",
        player_name=name,
        player_key=name.lower(),
        team="BUF",
        opponent="MIA",
        stat_type="pass_yds",
        line=245.5,
        side="more",
        line_type="standard",
        captured_at="",
        displayed_multiplier=None,
        injury_status="",
        book_over=-110,
        book_under=-110,
        leg_odds=-110,
        fair_p=prob,
    )
    return EvaluatedLeg(
        line=row,
        fair_p=prob,
        implied_p=0.52,
        edge=0.05,
        source="fair_p",
        family="lognormal",
        median=260.0,
        warn="",
        model_p=prob,
    )


def test_dated_card_writer_uses_canonical_schema(tmp_path: Path) -> None:
    leg_a = _leg("A", 0.60)
    leg_b = _leg("B", 0.55)
    csv_path, _md = write_dated_card_files(
        tmp_path, "2026-12-20", [[leg_a, leg_b]], "# card\n", "hardrock"
    )
    with csv_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        fields = reader.fieldnames or []
    assert fields == PRELOCK_CARD_FIELDS
    assert "market" in fields and "stat_type" not in fields
    assert "ticket_model_prob" in fields
    assert all(row["side"] == "over" for row in rows)
    assert float(rows[0]["ticket_model_prob"]) == pytest.approx(0.60 * 0.55)


def test_writer_rejects_five_leg_ticket(tmp_path: Path) -> None:
    legs = [_leg(f"P{index}", 0.55) for index in range(5)]
    with pytest.raises(ValueError, match="at most 4 legs"):
        write_dated_card_files(tmp_path, "2026-12-20", [legs], "# card\n", "hardrock")
