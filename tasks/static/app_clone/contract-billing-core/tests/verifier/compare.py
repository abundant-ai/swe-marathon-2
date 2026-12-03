"""Exact comparison of answers with the recorded ones, and the per-unit scores built on it.

`id` fields are left out everywhere: identifiers are any unique strings. Everything else must be equal with the same
JSON types (an integer is not a float, `true` is not 1). Answers nested deeper than MAX_DEPTH never equal a recorded
answer (none is nested that deep), and the walk over them is iterative, so no answer can exhaust the stack.
"""

from __future__ import annotations

MAX_DEPTH = 64
NOTE_NUMBERS = ("number", "invoice_number")


class TooDeep(Exception):
    pass


def strip_ids(value):
    """A copy of `value` without any `id` key; raises TooDeep past MAX_DEPTH levels."""
    if not isinstance(value, (dict, list)):
        return value
    root: list = [None]
    stack = [(value, root, 0, 1)]
    while stack:
        item, parent, slot, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise TooDeep
        if isinstance(item, dict):
            copy: dict | list = {}
            for key, child in item.items():
                if key == "id":
                    continue
                copy[key] = None
                if isinstance(child, (dict, list)):
                    stack.append((child, copy, key, depth + 1))
                else:
                    copy[key] = child
        else:
            copy = [None] * len(item)
            for index, child in enumerate(item):
                if isinstance(child, (dict, list)):
                    stack.append((child, copy, index, depth + 1))
                else:
                    copy[index] = child
        parent[slot] = copy
    return root[0]


def clean(value):
    """strip_ids, with an over-deep answer read as None (it then equals nothing recorded)."""
    try:
        return strip_ids(value)
    except TooDeep:
        return None


def same(a, b) -> bool:
    """Equal values with equal JSON types at every level (iterative; over-deep values are not equal)."""
    stack = [(a, b, 1)]
    while stack:
        x, y, depth = stack.pop()
        if depth > MAX_DEPTH or type(x) is not type(y):
            return False
        if isinstance(x, dict):
            if x.keys() != y.keys():
                return False
            stack.extend((x[k], y[k], depth + 1) for k in x)
        elif isinstance(x, list):
            if len(x) != len(y):
                return False
            stack.extend((p, q, depth + 1) for p, q in zip(x, y))
        elif x != y:
            return False
    return True


def without(obj: dict, names) -> dict:
    return {k: v for k, v in obj.items() if k not in names}


def invoice_score(expected: dict, got) -> float:
    """An invoice's weight is 1 + its fee count: its number carries 1 of it, and everything else (every other
    field and every fee, in order) carries the rest, all or nothing."""
    weight = 1 + len(expected["fees"])
    got = clean(got)
    if not isinstance(got, dict):
        return 0.0
    number = 1.0 if same(expected.get("number"), got.get("number")) else 0.0
    rest = (
        1.0 if same(without(expected, ("number",)), without(got, ("number",))) else 0.0
    )
    return (number + (weight - 1) * rest) / weight


def note_score(expected: dict, got) -> float:
    """A credit note's weight is 1 + its item count: its own and its invoice's numbers carry 1, everything else
    the rest, all or nothing."""
    weight = 1 + len(expected["items"])
    got = clean(got)
    if not isinstance(got, dict):
        return 0.0
    numbers = (
        1.0 if all(same(expected.get(k), got.get(k)) for k in NOTE_NUMBERS) else 0.0
    )
    rest = (
        1.0
        if same(without(expected, NOTE_NUMBERS), without(got, NOTE_NUMBERS))
        else 0.0
    )
    return (numbers + (weight - 1) * rest) / weight


def match_by_date(expected: list, got: list) -> tuple[list, list]:
    """Pairs (expected, got or None) matched on (issuing_date, position among that date's items), and the got items
    left over."""
    slots: dict[tuple, dict] = {}
    seen: dict[str, int] = {}
    for item in got:
        if not isinstance(item, dict):
            continue
        date = item.get("issuing_date")
        label = date if isinstance(date, str) else repr(date)
        key = (label, seen.get(label, 0))
        seen[label] = key[1] + 1
        slots[key] = item
    pairs = []
    count: dict[str, int] = {}
    for item in expected:
        label = item["issuing_date"]
        key = (label, count.get(label, 0))
        count[label] = key[1] + 1
        pairs.append((item, slots.pop(key, None)))
    return pairs, list(slots.values())


def exact(expected: dict, status: int | None, got) -> bool:
    return status == expected["status"] and same(expected["body"], clean(got))
