"""Public data and clickable-coordinate contract. No reference material or grader."""

import json


def load_json(data):
    def unique(items):
        out = {}
        for key, value in items:
            if key in out:
                raise ValueError("duplicate object key")
            out[key] = value
        return out

    def invalid(token):
        raise ValueError("non-JSON constant")

    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid)


def box_ok(box, frames):
    if (
        not isinstance(box, list)
        or len(box) != 5
        or not all(type(v) is int for v in box)
    ):
        return False
    pg, left, top, right, bottom = box
    if not 1 <= pg <= len(frames):
        return False
    frame = frames[pg - 1]
    return 0 <= left < right <= frame["width"] and 0 <= top < bottom <= frame["height"]


def header_ok(cell, value):
    if cell["headers"] is None:
        return value is None
    return type(value) is list and value == cell["headers"]


def valid_record(cell, record, frames):
    return (
        isinstance(record, dict)
        and {"text", "headers", "regions"} <= record.keys()
        and isinstance(record["text"], str)
        and header_ok(cell, record["headers"])
        and isinstance(record["regions"], list)
        and all(box_ok(box, frames) for box in record["regions"])
        and (cell["kind"] == "text" or not record["regions"])
    )


def contains(box, page, x, y):
    pg, left, top, right, bottom = box
    return pg == page and left <= x < right and top <= y < bottom


def checked(catalogue, frames, navigation):
    cells = {c["id"]: c for c in catalogue["cells"]}
    if (
        not isinstance(navigation, dict)
        or navigation.get("document") != catalogue["document"]
        or not isinstance(navigation.get("cells"), dict)
    ):
        raise ValueError("incorrect document or cell map")
    rows = navigation["cells"]
    if set(rows) - cells.keys():
        raise ValueError("unknown output cell")
    if any(
        not valid_record(cells[key], record, frames) for key, record in rows.items()
    ):
        raise ValueError("invalid navigation record")
    word_rows = sum(p["word_pixel_rows"] for p in frames)
    traversals = sum(b[4] - b[2] for record in rows.values() for b in record["regions"])
    if traversals > 8 * (1 + len(cells) + word_rows):
        raise ValueError("navigation exceeds published rectangle row allowance")
    return rows
