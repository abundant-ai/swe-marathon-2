"""Exact comparison of answers with the recorded ones, and the per-unit scores built on it.

`id` fields are left out everywhere: identifiers are any unique strings. Everything else must be equal with the same
JSON types (an integer is not a float, `true` is not 1).
"""

from __future__ import annotations

INVOICE_HEADER = (
    "number",
    "external_customer_id",
    "currency",
    "issuing_date",
    "due_date",
    "payment_term",
    "purchase_order",
    "external_contract_ids",
    "payment_status",
    "payment_overdue",
    "created_at",
)
INVOICE_TOTALS = (
    "fees_amount_cents",
    "taxes_amount_cents",
    "total_amount_cents",
    "credit_notes_amount_cents",
)
NOTE_HEADER = (
    "number",
    "invoice_number",
    "external_customer_id",
    "currency",
    "issuing_date",
    "reason",
    "created_at",
)
NOTE_TOTALS = (
    "sub_total_amount_cents",
    "taxes_amount_cents",
    "total_amount_cents",
    "applied_taxes",
)


def strip_ids(value):
    if isinstance(value, dict):
        return {k: strip_ids(v) for k, v in value.items() if k != "id"}
    if isinstance(value, list):
        return [strip_ids(v) for v in value]
    return value


def same(a, b) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def fields_equal(a: dict, b: dict, names) -> bool:
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    return all(k in b and same(a.get(k), b[k]) for k in names)


def lcs_share(expected: list, got) -> float:
    """Longest common subsequence of equal items over the longer list's length; 1 for two empty lists."""
    if not isinstance(got, list):
        return 0.0 if expected else 1.0
    if not expected and not got:
        return 1.0
    got = [strip_ids(x) for x in got[:2000]]
    n, m = len(expected), len(got)
    prev = [0] * (m + 1)
    for i in range(1, n + 1):
        cur = [0] * (m + 1)
        for j in range(1, m + 1):
            cur[j] = (
                prev[j - 1] + 1
                if same(expected[i - 1], got[j - 1])
                else max(prev[j], cur[j - 1])
            )
        prev = cur
    return prev[m] / max(n, m)


def invoice_score(expected: dict, got) -> float:
    if not isinstance(got, dict):
        return 0.0
    got = strip_ids(got)
    g1 = fields_equal(expected, got, INVOICE_HEADER)
    g2 = fields_equal(expected, got, INVOICE_TOTALS)
    g3 = lcs_share(expected["fees"], got.get("fees"))
    g4 = fields_equal(expected, got, ("applied_taxes",))
    return 0.10 * g1 + 0.30 * g2 + 0.45 * g3 + 0.15 * g4


def note_score(expected: dict, got) -> float:
    if not isinstance(got, dict):
        return 0.0
    got = strip_ids(got)
    return (
        0.2 * fields_equal(expected, got, NOTE_HEADER)
        + 0.4 * fields_equal(expected, got, NOTE_TOTALS)
        + 0.4 * lcs_share(expected["items"], got.get("items"))
    )


def match_by_date(expected: list, got: list) -> tuple[list, list]:
    """Pairs (expected, got or None) matched on (issuing_date, position among that date's items), and the got items
    left over."""
    slots: dict[tuple, dict] = {}
    seen: dict[str, int] = {}
    for item in got:
        if not isinstance(item, dict):
            continue
        date = item.get("issuing_date")
        key = (date if isinstance(date, str) else repr(date), seen.get(repr(date), 0))
        seen[repr(date)] = seen.get(repr(date), 0) + 1
        slots[key] = item
    pairs = []
    count: dict[str, int] = {}
    for item in expected:
        key = (item["issuing_date"], count.get(repr(item["issuing_date"]), 0))
        count[repr(item["issuing_date"])] = key[1] + 1
        pairs.append((item, slots.pop(key, None)))
    return pairs, list(slots.values())


def usage_score(expected: dict, status: int | None, got) -> float:
    if status != expected["status"]:
        return 0.0
    if expected["status"] != 200:
        return 1.0 if same(expected["body"], strip_ids(got)) else 0.0
    if not isinstance(got, dict) or not isinstance(got.get("usage"), dict):
        return 0.0
    want, have = expected["body"]["usage"], strip_ids(got["usage"])
    head = fields_equal(
        want, have, ("external_contract_id", "currency", "amount_cents")
    )
    return 0.2 * head + 0.8 * lcs_share(want["fees"], have.get("fees"))


def exact(expected: dict, status: int | None, got) -> bool:
    return status == expected["status"] and same(expected["body"], strip_ids(got))
