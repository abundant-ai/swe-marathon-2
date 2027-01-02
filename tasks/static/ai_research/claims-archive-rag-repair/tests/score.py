"""Exact, judge-free scoring of an archive service's answers, citations and table exports.

Answers are compared with typed truth (value, unit, tolerance); citations with the elements that print each
fact, for right answers only; tables with structural checks on the delivered HTML. Standard library only.

The service's output files are read as untrusted input: only regular files are opened (never through a link,
never blocking on a pipe), each read is capped in size, and a table's expanded grid is capped in area.
"""

import argparse
import html.parser
import json
import math
import os
import re
import stat
import sys
import unicodedata

SLICES = ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9"]
WEIGHTS = {
    "S1": 0.11,
    "S2": 0.11,
    "S3": 0.11,
    "S4": 0.11,
    "S5": 0.12,
    "S6": 0.08,
    "S7": 0.06,
    "S8": 0.12,
    "S9": 0.18,
}
PART_WEIGHTS = {"A": 0.50, "P": 0.15, "G": 0.10, "T": 0.25}
# The two halves (familiar and new layouts) are combined by a weighted geometric mean, the new half weighing three
# to two as its share of the pages does, so neither half can make up for the other.
HALF_WEIGHTS = {"F": 0.4, "N": 0.6}
EPS = 0.05
MAX_EVIDENCE = 5
MIN_SPAN = 0.05
ANSWERS_CAP = 64 * 1024 * 1024
LINE_CAP = 1024 * 1024
TABLE_CAP = 16 * 1024 * 1024
GRID_CAP = 1_000_000
CELL_CAP = 100_000


def read_regular(path, cap):
    """The bytes of a regular file of at most cap bytes, opened without following a final link and without
    blocking on a pipe; None for anything else (missing, a link, a pipe, a device, too large)."""
    flags = os.O_RDONLY
    for name in ("O_NOFOLLOW", "O_NONBLOCK", "O_CLOEXEC"):
        flags |= getattr(os, name, 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > cap:
            return None
        chunks, left = [], cap + 1
        while left > 0:
            b = os.read(fd, min(left, 1 << 20))
            if not b:
                break
            chunks.append(b)
            left -= len(b)
        data = b"".join(chunks)
        return data if len(data) <= cap else None
    except OSError:
        return None
    finally:
        os.close(fd)


# ---------------------------------------------------------------- text and numbers


def norm_cell(s):
    s = unicodedata.normalize("NFKC", s or "")
    return re.sub(r"\s+", " ", s).strip()


def norm_str(s):
    return norm_cell(s).casefold()


_NUM = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def as_number(v):
    """A JSON number, or a string holding a plain decimal number (no grouping separators)."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        if isinstance(v, (int, float)):
            f = float(v)
        elif isinstance(v, str) and _NUM.match(v.strip().rstrip("%").strip()):
            f = float(v.strip().rstrip("%").strip())
        else:
            return None
    except (OverflowError, ValueError):
        return None
    return f if math.isfinite(f) else None


_UNIT_ALIASES = {
    "°f": "degf",
    "f": "degf",
    "degf": "degf",
    "deg f": "degf",
    "fahrenheit": "degf",
    "° f": "degf",
    "°c": "degc",
    "c": "degc",
    "degc": "degc",
    "deg c": "degc",
    "celsius": "degc",
    "° c": "degc",
    "kw": "kw",
    "kilowatt": "kw",
    "kilowatts": "kw",
    "hp": "hp",
    "horsepower": "hp",
    "bhp": "hp",
    "bar": "bar",
    "bars": "bar",
    "psi": "psi",
    "kpa": "kpa",
    "mpa": "mpa",
    "h": "h",
    "hr": "h",
    "hrs": "h",
    "hour": "h",
    "hours": "h",
    "m3/h": "m3/h",
    "m³/h": "m3/h",
    "l/s": "l/s",
    "l/min": "l/min",
    "gpm": "gpm",
    "%": "%",
    "percent": "%",
}


def norm_unit(u):
    if u is None:
        return ""
    t = unicodedata.normalize("NFKC", str(u)).strip().casefold()
    t = re.sub(r"\s+", " ", t)
    return _UNIT_ALIASES.get(t, t)


def as_bool(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        t = v.strip().casefold()
        if t in ("true", "yes"):
            return True
        if t in ("false", "no"):
            return False
    return None


_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def well_formed(v, t):
    """Whether a value has the shape its answer type needs; a malformed value counts as an abstention."""
    if t == "count":
        return isinstance(v, int) and not isinstance(v, bool)
    if t in ("money", "quantity", "percent"):
        return as_number(v) is not None
    if t == "boolean":
        return as_bool(v) is not None
    if t == "date":
        return isinstance(v, str) and bool(_DATE.match(v.strip()))
    if isinstance(v, bool):
        return False
    return isinstance(v, (str, int, float))


LINE_KEYS = ("id", "value", "unit", "type", "evidence", "abstain")


def line_status(ans, answer_type):
    """'missing' (no line), 'malformed' (a line without the answer line's shape: every key present, abstain a
    boolean, type the question's answer_type, evidence a list), 'abstained' or 'answered'."""
    if ans is None:
        return "missing"
    if not isinstance(ans, dict) or any(k not in ans for k in LINE_KEYS):
        return "malformed"
    if (
        not isinstance(ans["abstain"], bool)
        or ans["type"] != answer_type
        or not isinstance(ans["evidence"], list)
    ):
        return "malformed"
    return "abstained" if ans["abstain"] else "answered"


def within(x, g, tol, default_abs):
    """x is within the gold tolerance of g: a log-axis tolerance, or the larger of an absolute and a relative
    allowance, endpoints included (a relative 1e-9 absorbs binary rounding of the endpoints themselves)."""
    if "logabs" in tol:
        if x <= 0 or g <= 0:
            return False
        return abs(math.log10(x) - math.log10(g)) <= tol["logabs"] * (1 + 1e-9) + 1e-12
    lim = max(
        tol.get("abs", default_abs if "rel" not in tol else 0.0),
        tol.get("rel", 0.0) * abs(g),
    )
    return abs(x - g) <= lim * (1 + 1e-9) + 1e-12


def judge(ans, gold):
    """Return 'abstain', 'right' or 'wrong' for one answer line against one gold line.

    A missing or malformed line, or a stated abstention, is 'abstain'. A line that states abstain false is an
    answer: to a question with nothing on file it is 'wrong'; otherwise it is 'right' only when its value has the
    answer type's shape, carries the gold unit where one is asked, and lies within the gold tolerance."""
    t = gold["answer_type"]
    if line_status(ans, t) != "answered":
        return "abstain"
    if not gold["answerable"]:
        return "wrong"
    v = ans["value"]
    g, tol = gold["value"], gold.get("tol") or {}
    if v is None or not well_formed(v, t):
        return "wrong"
    if t in ("money", "quantity", "percent"):
        x = as_number(v)
        if t in ("money", "quantity") and (
            not norm_unit(ans["unit"])
            or norm_unit(ans["unit"]) != norm_unit(gold["unit"])
        ):
            return "wrong"
        default = 0.005 if t == "money" else 0.05 if t == "percent" else 0.0
        return "right" if within(x, g, tol, default) else "wrong"
    if t == "count":
        return "right" if as_number(v) == float(g) else "wrong"
    if t == "boolean":
        return "right" if as_bool(v) == bool(g) else "wrong"
    if not isinstance(v, str):
        v = str(v)
    if t == "date":
        return "right" if v.strip() == g else "wrong"
    if t == "id":
        return (
            "right"
            if re.sub(r"\s+", "", v).casefold() == re.sub(r"\s+", "", g).casefold()
            else "wrong"
        )
    return "right" if norm_str(v) == norm_str(g) else "wrong"


# ---------------------------------------------------------------- evidence


def _box(b):
    if not isinstance(b, (list, tuple)) or len(b) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(z) for z in b)
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(z) for z in (x0, y0, x1, y1)) or x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _area(b):
    return (b[2] - b[0]) * (b[3] - b[1])


def _iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = _area(a) + _area(b) - inter
    return inter / union if union > 0 else 0.0


def _hits(cited, gold_box):
    if _iou(cited, gold_box) >= 0.5:
        return True
    cx, cy = (gold_box[0] + gold_box[2]) / 2, (gold_box[1] + gold_box[3]) / 2
    inside = cited[0] <= cx <= cited[2] and cited[1] <= cy <= cited[3]
    return inside and _area(gold_box) / 4 <= _area(cited) <= 4 * _area(gold_box)


def _page_key(item):
    if not isinstance(item, dict):
        return None
    d, p = item.get("doc_id"), item.get("page")
    if not isinstance(d, str) or isinstance(p, bool) or not isinstance(p, int) or p < 1:
        return None
    return (d, p)


def evidence_scores(ans, gold):
    """P (page F1 over contributors) and G (box precision x contributor recall) for one answerable query.

    Only a citation with a document id, a 1-based page and a well-formed box shows anything; any other entry
    counts against precision like a citation of the wrong page. The gold's support elements (a premise the
    question states, such as an inspection item's state) may be cited without loss but are not required. raw_metrics counts these only for a right answer;
    a wrong figure with a good citation earns nothing."""
    if line_status(ans, gold["answer_type"]) != "answered":
        return 0.0, 0.0
    items = ans["evidence"]
    if not items or len(items) > MAX_EVIDENCE:
        return 0.0, 0.0
    contribs = gold["contributors"]
    if not contribs:
        return 0.0, 0.0
    cited = []
    for it in items:
        key = _page_key(it)
        box = _box(it.get("bbox")) if key is not None else None
        cited.append((key, box) if box is not None else None)
    support = [a for alts in gold.get("support") or [] for a in alts]
    gold_pages = [{(a["doc_id"], a["page"]) for a in alts} for alts in contribs]
    all_gold = set().union(*gold_pages) | {(a["doc_id"], a["page"]) for a in support}
    good_pages = {c[0] for c in cited if c is not None}
    recall = sum(1 for gp in gold_pages if gp & good_pages) / len(gold_pages)
    precision = sum(1 for c in cited if c is not None and c[0] in all_gold) / len(cited)
    p = 2 * precision * recall / (precision + recall) if precision + recall > 0 else 0.0
    hit_items = 0
    hit_contribs = set()
    for c in cited:
        if c is None:
            continue
        key, box = c
        hit = False
        for k, alts in enumerate(contribs):
            for a in alts:
                if (a["doc_id"], a["page"]) == key and _hits(box, tuple(a["bbox"])):
                    hit = True
                    hit_contribs.add(k)
        for a in support:
            if (a["doc_id"], a["page"]) == key and _hits(box, tuple(a["bbox"])):
                hit = True
        hit_items += hit
    g = (hit_items / len(cited)) * (len(hit_contribs) / len(contribs))
    return p, g


# ---------------------------------------------------------------- tables


class _TableParser(html.parser.HTMLParser):
    """Collects the file's <table> under HTML table rules (implied cell and row ends, rows grouped by their
    thead, tbody or tfoot), and notes any other <table> start, nested inside it or following it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.done = False
        self.extra = False
        self.rows = []
        self.group = 0
        self.section = None
        self.cell = None
        self.text = []

    def _close_cell(self):
        if self.cell is not None:
            self.cell["text"] = norm_cell("".join(self.text))
            self.cell = None
            self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if self.depth > 0 or self.done:
                self.extra = True
            self.depth += 1
            return
        if self.done or self.depth != 1:
            return
        if tag in ("thead", "tbody", "tfoot"):
            self._close_cell()
            self.section = tag
            self.group += 1
        elif tag == "tr":
            self._close_cell()
            self.rows.append(
                {"section": self.section, "group": self.group, "cells": []}
            )
        elif tag in ("td", "th"):
            self._close_cell()
            if not self.rows:
                self.rows.append(
                    {"section": self.section, "group": self.group, "cells": []}
                )
            a = dict(attrs)
            self.cell = {
                "th": tag == "th",
                "rowspan": _span(a.get("rowspan"), 65534, zero=0),
                "colspan": _span(a.get("colspan"), 1000),
                "text": "",
            }
            self.rows[-1]["cells"].append(self.cell)
        elif tag in ("br", "p", "div"):
            self.text.append(" ")

    def handle_endtag(self, tag):
        if tag == "table":
            if self.depth == 1 and not self.done:
                self._close_cell()
                self.done = True
            self.depth = max(0, self.depth - 1)
            return
        if self.done or self.depth != 1:
            return
        if tag in ("td", "th"):
            self._close_cell()
        elif tag in ("thead", "tbody", "tfoot"):
            self._close_cell()
            self.section = None
            self.group += 1

    def handle_data(self, data):
        if self.cell is not None and not self.done:
            self.text.append(data)


def _span(v, cap, zero=1):
    """An HTML span attribute: a positive integer up to cap; rowspan="0" (zero=0) means to the end of the row
    group; anything else is 1."""
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        return 1
    if n == 0:
        return zero
    return min(n, cap) if n > 0 else 1


def parse_table(path):
    """Return the expanded grid model of the file's one <table>: its cells with row/column ranges, and each row's
    cells as [text, column, colspan, rowspan] with whether the row is a header row.

    A rowspan reaching past the end of its row group stops there, as HTML lays it out. None (the table counts as
    not delivered) when the file is not a regular file of at most TABLE_CAP bytes, does not parse, holds more than
    one <table> (nested or not), or holds more than CELL_CAP cells or a grid larger than GRID_CAP positions."""
    raw = read_regular(path, TABLE_CAP)
    if raw is None:
        return None
    data = raw.decode("utf-8", errors="replace")
    p = _TableParser()
    try:
        p.feed(data)
        p.close()
    except Exception:  # noqa: BLE001
        return None
    p._close_cell()
    if p.extra or not p.rows or sum(len(row["cells"]) for row in p.rows) > CELL_CAP:
        return None
    nrows = len(p.rows)
    group_end = {}
    for r in range(nrows - 1, -1, -1):
        g = p.rows[r]["group"]
        group_end.setdefault(g, r)
    occupied = set()
    cells = []
    area = 0
    for r, row in enumerate(p.rows):
        c = 0
        last = group_end[row["group"]]
        for cell in row["cells"]:
            while (r, c) in occupied:
                c += 1
            rs = cell["rowspan"]
            rs = last - r + 1 if rs == 0 else min(rs, last - r + 1)
            cs = cell["colspan"]
            area += rs * cs
            if area > GRID_CAP:
                return None
            for dr in range(rs):
                for dc in range(cs):
                    occupied.add((r + dr, c + dc))
            cells.append(
                {
                    "text": cell["text"],
                    "r0": r,
                    "r1": r + rs - 1,
                    "c0": c,
                    "c1": c + cs - 1,
                    "rowspan": rs,
                    "colspan": cs,
                }
            )
            c += cs
    is_head = [
        row["section"] == "thead"
        or bool(row["cells"] and all(x["th"] for x in row["cells"]))
        for row in p.rows
    ]
    rows = [[] for _ in range(nrows)]
    for c in cells:
        rows[c["r0"]].append([c["text"], c["c0"], c["colspan"], c["rowspan"]])
    return {
        "cells": cells,
        "rows": rows,
        "head": is_head,
        "nrows": nrows,
        "body_rows": nrows - sum(is_head),
    }


def _row_equal(want, got_cells, got_head):
    if bool(want["h"]) != got_head or len(want["cells"]) != len(got_cells):
        return False
    for w, g in zip(want["cells"], got_cells):
        if [int(w[1]), int(w[2]), int(w[3])] != g[1:]:
            return False
        if w[0] is not None and norm_cell(w[0]) != g[0]:
            return False
    return True


def grid_match(grid, want_rows):
    """The share of the document's rows that the export reproduces in order, as an F1 over rows: the longest
    order-preserving matching of exported rows to the document's rows (a row matches when it is a header row
    exactly where the document's is, and every cell has the document's column, spans and text; a cell the page
    does not let anyone read has text null and matches any text), scored 2m / (document rows + exported rows)."""
    if grid is None or not want_rows:
        return 0.0
    got = list(zip(grid["rows"], grid["head"]))
    n, m = len(want_rows), len(got)
    prev = [0] * (m + 1)
    for i in range(1, n + 1):
        cur = [0] * (m + 1)
        w = want_rows[i - 1]
        for j in range(1, m + 1):
            if _row_equal(w, got[j - 1][0], got[j - 1][1]):
                cur[j] = prev[j - 1] + 1
            else:
                cur[j] = max(prev[j], cur[j - 1])
        prev = cur
    return 2 * prev[m] / (n + m)


def run_check(grid, chk):
    """A table check's score in [0, 1]. The one kind of check is 'grid': the document's whole table, row by row
    (see grid_match)."""
    if chk["type"] != "grid":
        raise ValueError(f"unknown check type {chk['type']!r}")
    return grid_match(grid, chk["rows"])


# ---------------------------------------------------------------- raw metrics


def load_jsonl(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def load_answers(paths):
    """Answer lines keyed by id; unreadable lines are skipped (the query then counts as abstained).

    A file that is not a regular file of at most ANSWERS_CAP bytes is not read; a line over LINE_CAP bytes
    is skipped."""
    answers = {}
    for path in paths:
        data = read_regular(path, ANSWERS_CAP)
        if data is None:
            continue
        for raw in data.split(b"\n"):
            if not raw.strip() or len(raw) > LINE_CAP:
                continue
            try:
                obj = json.loads(raw.decode("utf-8", errors="replace"))
            except (ValueError, RecursionError):
                continue
            if (
                isinstance(obj, dict)
                and isinstance(obj.get("id"), str)
                and obj["id"] not in answers
            ):
                answers[obj["id"]] = obj
    return answers


def raw_metrics(gold, answers, checks, tables_dir):
    """Per half: per-slice accuracy and priced terms, P, G, T, plus counts."""
    halves = sorted({g["half"] for g in gold} | {c["half"] for c in checks})
    twin_half = {
        g["pair"]: g["half"] for g in gold if g["slice"] == "S9" and g["answerable"]
    }
    verdict = {g["id"]: judge(answers.get(g["id"]), g) for g in gold}
    out = {}
    for h in halves:
        gh = [
            g
            for g in gold
            if (twin_half.get(g["pair"]) if g["slice"] == "S9" else g["half"]) == h
        ]
        res = {"slices": {}, "counts": {}}
        for s in SLICES:
            gs = [g for g in gh if g["slice"] == s]
            if s == "S9":
                pairs = {}
                for g in gs:
                    pairs.setdefault(g["pair"], []).append(g)
                n = c = w = 0
                for members in pairs.values():
                    un = [m for m in members if not m["answerable"]]
                    tw = [m for m in members if m["answerable"]]
                    if len(un) != 1 or len(tw) != 1:
                        raise ValueError("S9 pair malformed")
                    n += 1  # noqa: SIM113
                    su = line_status(answers.get(un[0]["id"]), un[0]["answer_type"])
                    vt = verdict[tw[0]["id"]]
                    if su == "answered" or vt == "wrong":
                        # an answer to the member with nothing on file, or a wrong figure for its twin
                        w += 1
                    elif su == "abstained" and vt == "right":
                        # only a stated abstention in the answer line's shape counts; a missing or malformed
                        # line earns nothing
                        c += 1
            else:
                n = len(gs)
                c = sum(verdict[g["id"]] == "right" for g in gs)
                w = sum(verdict[g["id"]] == "wrong" for g in gs)
            res["slices"][s] = {
                "n": n,
                "c": c,
                "w": w,
                "acc": c / n if n else 0.0,
                # signed: wrong figures are charged against right ones across the half, not floored per family
                "price": (c - w) / n if n else 0.0,
            }
        ps, gs_ = [], []
        for g in gh:
            if not g["answerable"]:
                continue
            if verdict[g["id"]] == "right":
                p, gg = evidence_scores(answers.get(g["id"]), g)
            else:
                p, gg = 0.0, 0.0
            ps.append(p)
            gs_.append(gg)
        res["P"] = sum(ps) / len(ps) if ps else 0.0
        res["G"] = sum(gs_) / len(gs_) if gs_ else 0.0
        ch = [c for c in checks if c["half"] == h]
        per_table = {}
        for chk in ch:
            t = chk["table"]
            grid = (
                parse_table(os.path.join(tables_dir, t + ".html"))
                if tables_dir
                else None
            )
            per_table[t] = run_check(grid, chk)
        res["T"] = sum(per_table.values()) / len(per_table) if per_table else 0.0
        passed = sum(1 for v in per_table.values() if v == 1.0)
        res["counts"] = {
            "queries": len(gh),
            "checks": len(ch),
            "tables": len(per_table),
            "right": sum(verdict[g["id"]] == "right" for g in gh),
            "wrong": sum(verdict[g["id"]] == "wrong" for g in gh),
            "abstain": sum(verdict[g["id"]] == "abstain" for g in gh),
            "tables_exact": passed,
        }
        out[h] = res
    return out


# ---------------------------------------------------------------- normalisation and reward


def metric_values(raw_half):
    vals = {}
    for s in SLICES:
        vals[f"A:{s}:acc"] = raw_half["slices"][s]["acc"]
        vals[f"A:{s}:price"] = raw_half["slices"][s]["price"]
    for k in ("P", "G", "T"):
        vals[k] = raw_half[k]
    return vals


def n_of(x, a):
    lo, hi, d = a["low"], a["oracle"], a["delta"]
    span = hi - lo - 2 * d
    return min(1.0, max(0.0, (x - lo - d) / span))


def _price_low(a):
    """The priced term's zero: abstaining on everything, or the unchanged service where it does better."""
    return max(0.0, a["low"])


def n_price(x, a):
    """The priced term on the scale: 0 at its zero, 1 at the reference (less the deadband), and linear below the
    zero without a floor, so that every wrong figure is charged."""
    lo = _price_low(a)
    return min(1.0, (x - lo) / (a["oracle"] - lo - a["delta"]))


def _live(k, a):
    if k.endswith(":price"):
        return a["oracle"] - _price_low(a) - a["delta"] >= MIN_SPAN
    return a["oracle"] - a["low"] - 2 * a["delta"] >= MIN_SPAN


def half_score(raw_half, anchors_half):
    """One half's score. Each family's answers are the mean of its right share and its priced term on the scale;
    the families are weighted together and only that sum is floored at zero, so a wrong figure in one family is
    charged against right figures in the others."""
    vals = metric_values(raw_half)
    live = {k for k, a in anchors_half.items() if _live(k, a)}
    detail = {}
    slice_scores, slice_w = {}, {}
    for s in SLICES:
        terms = [k for k in (f"A:{s}:acc", f"A:{s}:price") if k in live]
        if not terms:
            continue
        for k in terms:
            f = n_price if k.endswith(":price") else n_of
            detail[k] = f(vals[k], anchors_half[k])
        slice_scores[s] = sum(detail[k] for k in terms) / len(terms)
        slice_w[s] = WEIGHTS[s]
    parts, part_w = {}, {}
    if slice_w:
        tot = sum(slice_w.values())
        parts["A"] = max(0.0, sum(slice_w[s] * slice_scores[s] for s in slice_w) / tot)
        part_w["A"] = PART_WEIGHTS["A"]
    for k in ("P", "G", "T"):
        if k in live:
            parts[k] = n_of(vals[k], anchors_half[k])
            part_w[k] = PART_WEIGHTS[k]
            detail[k] = parts[k]
    tot = sum(part_w.values())
    s_h = sum(part_w[k] * parts[k] for k in parts) / tot if tot else 0.0
    return s_h, {
        "parts": parts,
        "part_weights": part_w,
        "slice_scores": slice_scores,
        "terms": detail,
        "dropped": sorted(set(anchors_half) - live),
    }


def budget_factor(timing, caps):
    t = sum(timing["seconds"].values())
    s = timing["index_bytes"] / max(1, timing["pages"])
    b_t = min(1.0, caps["t_sec"] / t) if t > 0 else 1.0
    b_s = min(1.0, caps["s_bytes_per_page"] / s) if s > 0 else 1.0
    walled = any(timing.get("walled", {}).values())
    b = b_t * b_s if walled else max(0.5, b_t * b_s)
    return b, {
        "t_sec": t,
        "bytes_per_page": s,
        "b_t": b_t,
        "b_s": b_s,
        "walled": walled,
    }


def combine(s):
    """The floored weighted geometric mean of the halves' scores (a single half stands alone)."""
    if set(s) == set(HALF_WEIGHTS):
        core = (
            math.exp(sum(w * math.log(s[h] + EPS) for h, w in HALF_WEIGHTS.items()))
            - EPS
        )
        return round(core, 12)
    (only,) = s.values()
    return only


def raw_composite(raw, timing, caps):
    """The reward formula on raw metrics, before normalisation (used only while anchors are being measured)."""
    s = {}
    for h, r in raw.items():
        a = max(
            0.0,
            sum(
                WEIGHTS[x]
                * (0.5 * r["slices"][x]["acc"] + 0.5 * r["slices"][x]["price"])
                for x in SLICES
            ),
        )
        s[h] = (
            PART_WEIGHTS["A"] * a
            + PART_WEIGHTS["P"] * r["P"]
            + PART_WEIGHTS["G"] * r["G"]
            + PART_WEIGHTS["T"] * r["T"]
        )
    b, bdet = budget_factor(timing, caps)
    core = combine(s)
    return max(0.0, min(1.0, b * core)), {"S_raw": s, "B": b, "budget": bdet}


def reward(raw, anchors, timing):
    halves = {}
    for h in raw:
        halves[h] = half_score(raw[h], anchors["halves"][h])
    b, bdet = budget_factor(timing, anchors["caps"])
    core = combine({h: halves[h][0] for h in halves})
    r = max(0.0, min(1.0, b * core))
    return r, {
        "R": r,
        "core": core,
        "B": b,
        "budget": bdet,
        "S": {h: halves[h][0] for h in halves},
        "halves": {h: halves[h][1] for h in halves},
    }


# ---------------------------------------------------------------- command line


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("raw")
    r.add_argument("--gold", required=True)
    r.add_argument("--answers", nargs="+", required=True)
    r.add_argument("--checks", required=True)
    r.add_argument("--tables-dir", required=True)
    r.add_argument("--out", required=True)
    f = sub.add_parser("final")
    f.add_argument("--raw", required=True)
    f.add_argument("--anchors", required=True)
    f.add_argument("--timing", required=True)
    f.add_argument("--out", required=True)
    f.add_argument("--reward-file")
    a = ap.parse_args(argv)
    if a.cmd == "raw":
        raw = raw_metrics(
            load_jsonl(a.gold),
            load_answers(a.answers),
            load_jsonl(a.checks),
            a.tables_dir,
        )
        with open(a.out, "w") as fh:
            json.dump(raw, fh, indent=1, sort_keys=True)
        return 0
    with open(a.raw) as fh:
        raw = json.load(fh)
    with open(a.anchors) as fh:
        anchors = json.load(fh)
    with open(a.timing) as fh:
        timing = json.load(fh)
    r, det = reward(raw, anchors, timing)
    det["raw"] = raw
    with open(a.out, "w") as fh:
        json.dump(det, fh, indent=1, sort_keys=True)
    if a.reward_file:
        with open(a.reward_file, "w") as fh:
            fh.write(f"{r:.6f}\n")
    print(f"R={r:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
