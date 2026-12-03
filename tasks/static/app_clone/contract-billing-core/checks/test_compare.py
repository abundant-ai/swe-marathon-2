"""The checker's comparison and scoring on small hand-written answers (none of them taken from the reference)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))

from verifier import compare


def fee(code, start, end, cents, units="1", kind="fixed"):
    return {
        "external_contract_id": "c1",
        "rate_card_code": code,
        "kind": kind,
        "from_datetime": start,
        "to_datetime": end,
        "units": units,
        "precise_amount": f"{cents / 100:.6f}",
        "amount_cents": cents,
        "taxes_amount_cents": 0,
        "tax_codes": [],
        "in_advance": False,
    }


def invoice(number, date, fees, taxes=None):
    total = sum(f["amount_cents"] for f in fees)
    tax_total = sum(t["amount_cents"] for t in taxes or [])
    return {
        "number": number,
        "external_customer_id": "cus",
        "currency": "USD",
        "issuing_date": date,
        "due_date": date,
        "payment_term": {"type": "on_issue"},
        "purchase_order": None,
        "external_contract_ids": ["c1"],
        "payment_status": "pending",
        "payment_overdue": False,
        "fees_amount_cents": total,
        "taxes_amount_cents": tax_total,
        "total_amount_cents": total + tax_total,
        "credit_notes_amount_cents": 0,
        "applied_taxes": taxes or [],
        "created_at": f"{date}T00:00:00.000Z",
        "fees": fees,
    }


A = fee("platform", "2027-01-01T00:00:00.000Z", "2027-02-01T00:00:00.000Z", 4900)
B = fee(
    "usage",
    "2027-01-01T00:00:00.000Z",
    "2027-01-15T00:00:00.000Z",
    120,
    "40",
    "metered",
)
C = fee(
    "usage",
    "2027-01-15T00:00:00.000Z",
    "2027-02-01T00:00:00.000Z",
    300,
    "75",
    "metered",
)
VAT = [
    {
        "tax_code": "vat",
        "tax_name": "VAT",
        "tax_rate": "20",
        "base_amount_cents": 5320,
        "amount_cents": 1064,
    }
]


def test_types_must_match():
    assert compare.same({"a": 1}, {"a": 1})
    assert not compare.same({"a": 1}, {"a": 1.0})
    assert not compare.same({"a": True}, {"a": 1})
    assert not compare.same([1, 2], [2, 1])
    assert not compare.same({"a": 1}, {"a": 1, "b": None})


def test_ids_are_ignored_everywhere():
    got = {"id": "x", "fees": [{"id": "y", "n": 1}]}
    assert compare.strip_ids(got) == {"fees": [{"n": 1}]}


def test_deep_answers_never_match_and_never_raise():
    deep = []
    for _ in range(100_000):
        deep = [deep]
    assert compare.clean(deep) is None
    assert not compare.same(deep, deep)
    assert not compare.exact({"status": 200, "body": {"a": 1}}, 200, deep)
    assert (
        compare.invoice_score(invoice("INV-000001", "2027-02-01", [A]), {"fees": deep})
        == 0.0
    )


def test_exact_invoice_scores_one():
    want = invoice("INV-000001", "2027-02-01", [A, B, C], VAT)
    got = dict(want, id="anything")
    assert compare.invoice_score(want, got) == 1.0


def test_one_wrong_fee_leaves_only_the_number():
    want = invoice("INV-000001", "2027-02-01", [A, B, C], VAT)
    wrong = dict(C, amount_cents=301)
    got = invoice("INV-000001", "2027-02-01", [A, B, wrong], VAT)
    # weight 1 + 3 fees: the number holds (1), the rest of the invoice is wrong (3)
    assert abs(compare.invoice_score(want, got) - 1 / 4) < 1e-12


def test_wrong_number_costs_one_unit_of_the_weight():
    want = invoice("INV-000002", "2027-03-01", [A, B, C])
    got = dict(want, number="INV-000003")
    assert abs(compare.invoice_score(want, got) - 3 / 4) < 1e-12


def test_fee_order_and_extra_fees_make_the_invoice_wrong():
    want = invoice("INV-000002", "2027-03-01", [A, B, C])
    assert (
        compare.invoice_score(want, invoice("INV-000002", "2027-03-01", [A, C, B]))
        == 1 / 4
    )
    assert (
        compare.invoice_score(want, invoice("INV-000002", "2027-03-01", [A, B, C, A]))
        == 1 / 4
    )


def test_header_field_makes_the_invoice_wrong():
    want = invoice("INV-000003", "2027-04-01", [A])
    got = dict(want, payment_overdue=True)
    assert abs(compare.invoice_score(want, got) - 0.5) < 1e-12


def test_credit_note_numbers_and_rest():
    item = {
        "external_contract_id": "c1",
        "rate_card_code": "platform",
        "from_datetime": "2027-01-20T00:00:00.000Z",
        "to_datetime": "2027-02-01T00:00:00.000Z",
        "precise_amount": "18.960000",
        "amount_cents": 1896,
        "tax_codes": [],
    }
    want = {
        "number": "CN-000001",
        "invoice_number": "INV-000001",
        "external_customer_id": "cus",
        "currency": "USD",
        "issuing_date": "2027-01-20",
        "reason": "contract_terminated",
        "items": [item],
        "applied_taxes": [],
        "sub_total_amount_cents": 1896,
        "taxes_amount_cents": 0,
        "total_amount_cents": 1896,
        "created_at": "2027-01-20T00:00:00.000Z",
    }
    assert compare.note_score(want, dict(want, id="n")) == 1.0
    assert compare.note_score(want, dict(want, invoice_number="INV-000002")) == 0.5
    assert (
        compare.note_score(want, dict(want, items=[dict(item, amount_cents=1895)]))
        == 0.5
    )


def test_matching_by_issuing_date_and_position():
    w1, w2 = (
        invoice("INV-000001", "2027-02-01", [A]),
        invoice("INV-000002", "2027-02-01", [B]),
    )
    w3 = invoice("INV-000003", "2027-03-01", [C])
    g_extra = invoice("INV-000009", "2027-05-01", [A])
    pairs, extra = compare.match_by_date([w1, w2, w3], [w1, w2, g_extra])
    assert [p[1] is not None for p in pairs] == [True, True, False]
    assert extra == [g_extra]


def test_exact_needs_status_and_body():
    want = {
        "status": 422,
        "body": {"error_details": {"start_date": ["start_date_in_past"]}},
    }
    assert compare.exact(
        want, 422, {"error_details": {"start_date": ["start_date_in_past"]}}
    )
    assert not compare.exact(
        want, 400, {"error_details": {"start_date": ["start_date_in_past"]}}
    )
    assert not compare.exact(
        want, 422, {"error_details": {"start_date": ["invalid_format"]}}
    )
