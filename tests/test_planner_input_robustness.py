"""A Crisis Card read aloud on stage must not fail on transcription shape.

Two live failures on 2026-08-04, both after the model had already understood the
card correctly:

* ``contract_source_text`` is an audit quote, not a decision input, yet omitting
  it failed the whole turn. Two of six live runs returned 502 that way.
* The operator typed "ORD 005"; 06_ORDERS keys the row ORD-005. The chat looked
  right and execution failed later with "target does not belong to the baseline".
"""

from __future__ import annotations

import pytest

from app.schema.plannerAgent import CrisisChange, PlannerContractPayload


def _change(**overrides) -> CrisisChange:
    base = dict(
        change_id="change-1",
        category="deadline",
        operation="DELAY_BY",
        value=10,
        unit="DAYS",
        scope="SPECIFIC_ORDERS",
        target_record_ids=["ORD-005"],
        source_text="ORD 005 giao trễ 10 ngày",
        confidence=0.95,
    )
    base.update(overrides)
    return CrisisChange(**base)


@pytest.mark.parametrize(
    ("typed", "canonical"),
    [
        ("ORD 005", "ORD-005"),
        ("ord-005", "ORD-005"),
        ("ORD005", "ORD-005"),
        ("ord_005", "ORD-005"),
        ("  CON 004  ", "CON-004"),
        ("inv 005", "INV-005"),
    ],
)
def test_a_record_id_is_normalised_to_the_workbook_shape(typed, canonical):
    assert _change(target_record_ids=[typed]).target_record_ids == [canonical]


def test_two_spellings_of_one_order_are_still_a_duplicate():
    with pytest.raises(ValueError, match="unique"):
        _change(target_record_ids=["ORD 005", "ord-005"])


def test_an_unrecognised_token_is_left_alone_rather_than_mangled():
    """Only the shape is repaired; an id the baseline lacks must still fail there."""
    assert _change(target_record_ids=["SOMETHING-ELSE"]).target_record_ids == [
        "SOMETHING-ELSE"
    ]


def test_a_missing_audit_quote_no_longer_fails_the_turn():
    payload = PlannerContractPayload(
        contract_id="CON-004",
        contract_match_basis="EXACT_ID",
        contract_confidence=1.0,
    )
    assert payload.contract_source_text == "CON-004"


def test_a_quote_the_model_did_supply_is_kept():
    payload = PlannerContractPayload(
        contract_id="CON-004",
        contract_match_basis="EXACT_ID",
        contract_source_text="Hợp đồng CON-004",
        contract_confidence=1.0,
    )
    assert payload.contract_source_text == "Hợp đồng CON-004"


def test_an_unidentified_contract_still_has_no_quote_to_invent():
    payload = PlannerContractPayload(
        contract_id=None,
        contract_match_basis="AMBIGUOUS",
        contract_confidence=0.2,
        missing_fields=["contract_id"],
    )
    assert payload.contract_source_text is None
