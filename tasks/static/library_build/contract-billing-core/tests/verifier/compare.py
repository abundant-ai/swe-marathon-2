"""Exact comparison of answers with the recorded ones, and the per-unit scores built on it.

Where a recorded answer carries an identifier, it holds ID_MARK: the answer compared must carry a non-empty string
there (identifiers are any unique strings). Everything else must be equal with the same JSON types (an integer is
not a float, `true` is not 1). Answers nested deeper than MAX_DEPTH never equal a recorded answer (none is nested that
deep), and every walk over them is iterative, so no answer can exhaust the stack.
"""

from __future__ import annotations

MAX_DEPTH = 64
ID_MARK = "<id>"
NOTE_NUMBERS = ("number", "invoice_number")


class TooDeep(Exception):
    pass


def depth_ok(value) -> bool:
    """Whether `value` is nested at most MAX_DEPTH levels."""
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if depth > MAX_DEPTH:
            return False
        if isinstance(item, dict):
            stack.extend(
                (child, depth + 1)
                for child in item.values()
                if isinstance(child, (dict, list))
            )
        elif isinstance(item, list):
            stack.extend(
                (child, depth + 1) for child in item if isinstance(child, (dict, list))
            )
    return True


def clean(value):
    """`value` when it is nested at most MAX_DEPTH levels, else None (it then equals nothing recorded)."""
    return value if depth_ok(value) else None


def same(want, got) -> bool:
    """Equal values with equal JSON types at every level; ID_MARK in `want` takes any non-empty string."""
    stack = [(want, got, 1)]
    while stack:
        x, y, depth = stack.pop()
        if depth > MAX_DEPTH:
            return False
        if x == ID_MARK and type(x) is str:
            if type(y) is not str or not y:
                return False
            continue
        if type(x) is not type(y):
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
    """A credit note's own and its invoice's numbers carry one part of its weight in (1 + its item count), and
    everything else the rest, all or nothing."""
    parts = 1 + len(expected["items"])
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
    return (numbers + (parts - 1) * rest) / parts


def date_keys(items: list) -> list:
    """For each item, (issuing_date, position among that date's items); an item that is not an object, or whose
    date is not a string, gets a key no recorded item has."""
    seen: dict[str, int] = {}
    out = []
    for n, item in enumerate(items):
        date = item.get("issuing_date") if isinstance(item, dict) else None
        if not isinstance(date, str):
            out.append(("", -1 - n))
            continue
        k = seen.get(date, 0)
        seen[date] = k + 1
        out.append((date, k))
    return out


def pair_indices(expected: list, got: list) -> tuple[list, list]:
    """For each expected item, the index in `got` of the item with the same (issuing_date, position among that date's
    items), or None; and the indices of the got items left over (rows that are not objects among them)."""
    slots = {key: n for n, key in enumerate(date_keys(got))}
    paired = [slots.pop(key, None) for key in date_keys(expected)]
    return paired, sorted(slots.values())


def match_by_date(expected: list, got: list) -> tuple[list, list]:
    """Pairs (expected, got or None) matched on (issuing_date, position among that date's items), and the got items
    left over (rows that are not objects among them)."""
    paired, left = pair_indices(expected, got)
    return [
        (want, None if j is None else got[j]) for want, j in zip(expected, paired)
    ], [got[j] for j in left]


def in_place(paired: list) -> set:
    """The positions i of `paired` (got indices, None where unpaired) whose items keep the recorded order: those on
    one longest run of strictly increasing got indices. A row moved elsewhere in the list falls out of it, and so
    does one of two rows that swapped places."""
    tails: list[
        int
    ] = []  # tails[k]: position in `paired` ending the best increasing run of length k + 1
    back: dict[int, int | None] = {}
    for i, j in enumerate(paired):
        if j is None:
            continue
        lo, hi = 0, len(tails)
        while lo < hi:
            mid = (lo + hi) // 2
            if paired[tails[mid]] < j:
                lo = mid + 1
            else:
                hi = mid
        back[i] = tails[lo - 1] if lo else None
        if lo == len(tails):
            tails.append(i)
        else:
            tails[lo] = i
    kept, i = set(), (tails[-1] if tails else None)
    while i is not None:
        kept.add(i)
        i = back[i]
    return kept


def document_points(
    expected: list, got: list, weights: list, graded, scorer, extra_weight
) -> tuple[float, list]:
    """The points a final list of invoices (or credit notes) earns, and each expected item's score.

    Each expected item at a position in `graded` earns weight x its score (`scorer`), and only while it keeps the
    recorded order among the paired items (see in_place). Listed items that match none recorded make the list
    wrong in two ways at once: the points earned are scaled by recorded / (recorded + extra), and the weight of the
    extra items (`extra_weight` of each) is taken off. The result never falls below 0, so a wrong list costs at most
    the list's own points."""
    paired, left = pair_indices(expected, got)
    ordered = in_place(paired)
    scores, points = [], 0.0
    for i, (want, j) in enumerate(zip(expected, paired)):
        score = scorer(want, got[j]) if j is not None and i in ordered else 0.0
        scores.append(score)
        if i in graded:
            points += weights[i] * score
    if left:
        points = points * len(expected) / (len(expected) + len(left)) - sum(
            extra_weight(got[j]) for j in left
        )
    return max(0.0, points), scores


def find(items: list, key) -> dict | None:
    """The item at (issuing_date, position) in `items`, or None."""
    for item, k in zip(items, date_keys(items)):
        if list(k) == list(key):
            return item
    return None


def listing_ok(expected: list, metas: list, got_items: list, got_metas: list) -> bool:
    """A final list as a whole: every row an object with a non-empty, distinct id, the numbers in the recorded
    order, and the recorded page metadata."""
    if len(got_items) != len(expected) or not all(
        isinstance(i, dict) for i in got_items
    ):
        return False
    ids = [i.get("id") for i in got_items]
    if not all(isinstance(x, str) and x for x in ids) or len(set(ids)) != len(ids):
        return False
    if [i.get("number") for i in got_items] != [i["number"] for i in expected]:
        return False
    return same(metas, got_metas)


def exact(expected: dict, status: int | None, got) -> bool:
    return status == expected["status"] and same(expected["body"], clean(got))
