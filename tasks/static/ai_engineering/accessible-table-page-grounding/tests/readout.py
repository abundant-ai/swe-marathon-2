"""Compare full half-open clickable word regions against a separately sealed physical ledger."""

import collections

from navigation_format import box_ok, checked, header_ok


def masks(boxes):
    rows = {}
    for pg, left, top, right, bottom in boxes:
        bits = ((1 << (right - left)) - 1) << left
        for y in range(top, bottom):
            key = (pg, y)
            rows[key] = rows.get(key, 0) | bits
    return rows


def document_score(catalogue, truth, answer):
    if truth["document"] != catalogue["document"]:
        raise ValueError("wrong truth document")
    frames = truth["pages"]
    cells = {c["id"]: c for c in catalogue["cells"]}
    expected = {c["id"] for c in cells.values() if c["kind"] == "text"}
    targets = collections.defaultdict(list)
    for pg, page in enumerate(frames, 1):
        for key, rect in page["words"]:
            box = [pg, *rect]
            if not box_ok(box, frames) or (key is not None and key not in expected):
                raise ValueError("invalid staged word")
            targets[key].append(box)
    if set(targets) - {None} != expected or set(truth["eligible"]) != expected:
        raise ValueError("unexplained catalogue/physical coverage loss")
    try:
        rows = checked(catalogue, frames, answer)
        wellformed = True
    except (TypeError, ValueError):
        rows = {}
        wellformed = False
    seen = collections.defaultdict(int)
    multiple = collections.defaultdict(int)
    for row in rows.values():
        for index, bits in masks(row["regions"]).items():
            multiple[index] |= seen[index] & bits
            seen[index] |= bits
    counts = collections.Counter(valid_document=int(wellformed))
    pieces = {}
    for key, cell in cells.items():
        pred = rows.get(key, {})
        actual = masks(pred.get("regions", []))
        wanted = masks(targets.get(key, []))
        text = type(pred.get("text")) is str and " ".join(
            pred["text"].split()
        ) == " ".join(cell["text"].split())
        hdr = "headers" in pred and header_ok(cell, pred["headers"])
        unique = sum(
            (bitset & actual.get(index, 0) & ~multiple.get(index, 0)).bit_count()
            for index, bitset in wanted.items()
        )
        wanted_px = sum(x.bit_count() for x in wanted.values())
        claimed_px = sum(x.bit_count() for x in actual.values())
        wrong_px = sum((v & ~wanted.get(i, 0)).bit_count() for i, v in actual.items())
        located = key in expected and unique == wanted_px and wrong_px == 0
        joint = located and text and hdr
        counts.update(
            cells=1,
            text_correct=int(text),
            headers_known=int(cell["headers"] is not None),
            headers_schema_correct=int(hdr),
            grounded_total=int(key in expected),
            grounded_correct=int(located),
            joint_correct=int(joint),
            target_pixels=wanted_px,
            unique_correct_pixels=unique,
            claimed_pixels=claimed_px,
            foreign_or_whitespace_pixels=wrong_px,
        )
        pieces[key] = {
            "text": text,
            "headers": hdr,
            "eligible": key in expected,
            "located": located,
            "joint": joint,
        }
    return {"counts": dict(counts), "cells": pieces}


def aggregate(documents):
    totals = collections.Counter()
    for record in documents:
        totals.update(record["counts"])
    if not totals["grounded_total"]:
        raise ValueError("empty trusted grounded population")
    raw = totals["joint_correct"] / totals["grounded_total"]
    return {
        "formula": "accessible-table-clickable-word-union/v2",
        "score_raw": raw,
        "reward": raw,
        "passed": totals["joint_correct"],
        "total": totals["grounded_total"],
        "components": dict(totals),
    }
