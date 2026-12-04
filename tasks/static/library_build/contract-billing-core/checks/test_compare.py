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
        "id": compare.ID_MARK,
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


def test_an_id_must_be_a_non_empty_string_where_one_was_recorded():
    want = {"id": compare.ID_MARK, "fees": [{"id": compare.ID_MARK, "n": 1}]}
    assert compare.same(want, {"id": "x", "fees": [{"id": "y", "n": 1}]})
    assert not compare.same(want, {"id": "", "fees": [{"id": "y", "n": 1}]})
    assert not compare.same(want, {"id": 7, "fees": [{"id": "y", "n": 1}]})
    assert not compare.same(want, {"fees": [{"id": "y", "n": 1}]})
    assert not compare.same({"n": 1}, {"id": "x", "n": 1})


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
        "id": compare.ID_MARK,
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


def test_rows_that_are_not_objects_are_left_over():
    w1 = invoice("INV-000001", "2027-02-01", [A])
    pairs, extra = compare.match_by_date([w1], [None, dict(w1, id="a")])
    assert pairs[0][1] is not None
    assert extra == [None]


def test_a_final_list_is_checked_whole():
    w1, w2 = (
        invoice("INV-000001", "2027-02-01", [A]),
        invoice("INV-000002", "2027-03-01", [B]),
    )
    meta = [{"current_page": 1, "next_page": None}]
    good = [dict(w1, id="a"), dict(w2, id="b")]
    assert compare.listing_ok([w1, w2], meta, good, meta)
    assert not compare.listing_ok([w1, w2], meta, good[::-1], meta)
    assert not compare.listing_ok(
        [w1, w2], meta, [dict(w1, id="a"), dict(w2, id="a")], meta
    )
    assert not compare.listing_ok([w1, w2], meta, good + [None], meta)
    assert not compare.listing_ok(
        [w1, w2], meta, good, [{"current_page": 1, "next_page": 2}]
    )


def test_find_by_date_and_position():
    w1, w2 = (
        invoice("INV-000001", "2027-02-01", [A]),
        invoice("INV-000002", "2027-02-01", [B]),
    )
    assert compare.find([w1, w2], ["2027-02-01", 1]) is w2
    assert compare.find([w1, w2], ["2027-03-01", 0]) is None


def listed(*rows):
    return [dict(row, id=f"id-{n}") for n, row in enumerate(rows)]


def points(expected, got, graded=None):
    return compare.document_points(
        expected,
        got,
        [1 + len(w["fees"]) for w in expected],
        set(range(len(expected))) if graded is None else graded,
        compare.invoice_score,
        lambda row: 1 + len(row.get("fees") or []) if isinstance(row, dict) else 1,
    )


def month(n):
    return f"2027-{n:02d}-01"


def history(count):
    return [invoice(f"INV-{n:06d}", month(n), [A, B]) for n in range(1, count + 1)]


def test_an_exact_list_earns_every_point():
    want = history(6)
    got, scores = points(want, listed(*want))
    assert got == 18 and scores == [1.0] * 6


def test_extra_rows_are_not_free_when_nothing_is_missing():
    want = history(6)
    fabricated = [invoice(f"INV-9{n:05d}", month(n), [A]) for n in range(7, 9)]
    got, _ = points(want, listed(*want, *fabricated))
    # 18 points scaled by 6 / 8, less 2 for each of the two extra rows
    assert abs(got - (18 * 6 / 8 - 4)) < 1e-9
    many = [invoice(f"INV-9{n:05d}", month(n), [A]) for n in range(7, 12)]
    assert points(want, listed(*want, *many))[0] == 0.0


def test_every_invoice_listed_twice_earns_nothing():
    want = history(6)
    doubled = [row for w in want for row in (w, w)]
    got, _ = points(want, listed(*doubled))
    assert got == 0.0


def test_rows_out_of_their_recorded_order_earn_nothing():
    want = history(6)
    swapped = [want[0], want[4], want[2], want[3], want[1], want[5]]
    got, scores = points(want, listed(*swapped))
    assert scores.count(0.0) == 2 and got == 12
    got, scores = points(want, listed(*want[::-1]))
    assert scores.count(1.0) == 1 and got == 3
    moved = [want[5], *want[:5]]
    got, scores = points(want, listed(*moved))
    assert scores.count(0.0) == 1


def test_a_misdated_history_scores_no_lower_than_none_at_all():
    want = history(4)
    late = [
        dict(w, issuing_date=w["issuing_date"].replace("-01", "-02", 1)) for w in want
    ]
    assert points(want, listed(*late))[0] == 0.0
    assert points(want, [])[0] == 0.0


def test_only_the_graded_rows_count_but_every_row_must_be_in_place():
    want = history(6)
    got, _ = points(want, listed(*want), graded={0, 5})
    assert got == 6
    wrong = [want[0], *[dict(w, total_amount_cents=1) for w in want[1:5]], want[5]]
    assert points(want, listed(*wrong), graded={0, 5})[0] == 6


def test_in_place_keeps_one_longest_increasing_run():
    assert compare.in_place([0, 1, 2, 3]) == {0, 1, 2, 3}
    assert compare.in_place([0, None, 2, 1]) in ({0, 2}, {0, 3})
    assert compare.in_place([3, 0, 1, 2]) == {1, 2, 3}
    assert compare.in_place([]) == set()


def test_the_gate_sample_spreads_from_first_to_last():
    from verifier import l1

    sample = l1.graded(list(range(40)), "gate")
    assert len(sample) == l1.GATE_SAMPLE and min(sample) == 0 and max(sample) == 39
    assert l1.graded(list(range(40)), None) == set(range(40))
    assert l1.graded(list(range(3)), "gate") == {0, 1, 2}


def test_an_object_read_by_id_must_carry_that_id():
    from verifier import l1

    want = invoice("INV-000001", month(2), [A])
    item = {"status": 200, "body": {"invoice": want}}
    have = dict(want, id="inv-7")

    def answering(ident):
        return lambda method, path: (200, {"invoice": dict(want, id=ident)})

    assert l1.L1.by_id(answering("inv-7"), "/api/v2/invoices/", "invoice", have, item)
    assert not l1.L1.by_id(
        answering("SOMETHING-ELSE"), "/api/v2/invoices/", "invoice", have, item
    )
    assert not l1.L1.by_id(
        answering("inv-7"), "/api/v2/invoices/", "invoice", dict(have, id=""), item
    )


def test_a_contract_keeps_its_id_between_reads():
    from verifier import l1

    reader = l1.L1.__new__(l1.L1)
    reader.contract_ids = {}
    want = {
        "status": 200,
        "body": {
            "contract": {
                "id": compare.ID_MARK,
                "created_at": "2027-01-01T00:00:00.000Z",
            }
        },
    }
    first = {"contract": {"id": "con-1", "created_at": "2027-01-01T00:00:00.000Z"}}
    assert reader.same_contract((0, 1), "c1", want, first)
    assert reader.same_contract((0, 1), "c1", want, first)
    assert not reader.same_contract(
        (0, 1), "c1", want, {"contract": dict(first["contract"], id="con-2")}
    )
    later = {
        "status": 200,
        "body": {
            "contract": {
                "id": compare.ID_MARK,
                "created_at": "2027-06-01T00:00:00.000Z",
            }
        },
    }
    assert reader.same_contract((0, 1), "c1", later, {"contract": {"id": "con-2"}})
    assert reader.same_contract(
        (0, 1), "c1", {"status": 404, "body": {}}, {"status": 404}
    )


def test_a_recording_without_the_final_reads_is_refused():
    from verifier import l1

    check = {
        "kind": "check",
        "cust": 0,
        "at": 0,
        "final": True,
        "expect": {"summary": [], "contracts": {}, "usage": {}},
    }
    golden = {
        "orgs": [{"actions": [check]}],
        "customers": [{"org": 0, "cust": 0, "family": "C0"}],
        "l2": {},
    }
    problems = l1.recording_problems(golden)
    assert problems and "lacks" in problems[0]
